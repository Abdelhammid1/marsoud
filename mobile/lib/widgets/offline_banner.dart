// MARSOUD-MOBILE-OFFLINE-01 (Abdelhamid 2026-12-17) — batch 6:
// offline badge + «آخر تحديث» stamp + queued-actions indicator.
//
// Shown in the home shell above every screen whenever the app is
// serving cached reads or holding queued low-risk actions, so
// stale data is never presented as live. Emerald/navy identity,
// Material icons only, no emoji.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../app/theme.dart';
import '../data/auth_state.dart';
import '../data/offline.dart';

String _formatWhen(DateTime t) {
  final hour12 = t.hour % 12 == 0 ? 12 : t.hour % 12;
  final minute = t.minute.toString().padLeft(2, '0');
  final period = t.hour < 12 ? 'صباحًا' : 'مساءً';
  return '${t.day}/${t.month}/${t.year} $hour12:$minute $period';
}

class OfflineBanner extends ConsumerWidget {
  const OfflineBanner({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final status = ref.watch(offlineStatusProvider);
    if (!status.offline &&
        status.pendingActions == 0 &&
        status.lastQueueError == null) {
      return const SizedBox.shrink();
    }

    final lines = <String>[];
    if (status.offline) {
      final when = status.lastUpdatedAt == null
          ? ''
          : ' — آخر تحديث: '
              '${_formatWhen(status.lastUpdatedAt!)}'
              '${status.lastSurfaceAr == null ? '' : ' (${status.lastSurfaceAr})'}';
      lines.add('وضع عدم الاتصال: البيانات المعروضة محفوظة على '
          'الجهاز$when');
    }
    if (status.pendingActions > 0) {
      lines.add('${status.pendingActions} إجراء محفوظ في طابور '
          'عدم الاتصال، سيُرسل عند عودة الاتصال.');
    }
    if (status.lastQueueError != null) {
      lines.add(status.lastQueueError!);
    }

    return Container(
      width: double.infinity,
      margin: const EdgeInsets.fromLTRB(12, 8, 12, 0),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: BrandColors.amber50,
        border: Border.all(color: BrandColors.amber700),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Icon(Icons.cloud_off_outlined,
              color: BrandColors.amber700, size: 20),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              lines.join('\n'),
              style: const TextStyle(
                color: BrandColors.navy900,
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                height: 1.6,
              ),
            ),
          ),
          TextButton(
            onPressed: () async {
              final session = ref.read(authProvider).valueOrNull;
              if (session == null ||
                  session.activeCompanyId == null) {
                return;
              }
              final api = ref.read(apiClientProvider);
              final result = await OfflineQueue.flush(api,
                  session.user.id, session.activeCompanyId!);
              final notifier =
                  ref.read(offlineStatusProvider.notifier);
              if (result.$2 > 0) {
                notifier.setQueueError(
                    'تعذّر إرسال ${result.$2} إجراء محفوظ: '
                    '${result.$3 ?? ''}');
              } else {
                notifier.setQueueError(null);
                if (result.$1 > 0) notifier.markOnline();
              }
              notifier.setPending(await OfflineQueue.pendingCount(
                  session.user.id, session.activeCompanyId!));
            },
            child: const Text('إعادة المحاولة'),
          ),
        ],
      ),
    );
  }
}
