// MARSOUD-PUSH-COMPLETE-01 (Abdelhamid 2026-12-19) — push
// preferences: one master switch + plain-Arabic category
// switches, company switch for owner/admin, and honest status
// (OS permission denied / Firebase not in this build / company
// or platform off) instead of silent failure. The in-app bell
// is never affected by these switches.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/push_service.dart';
import '../../widgets/error_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

class PushPreferencesScreen extends ConsumerStatefulWidget {
  const PushPreferencesScreen({super.key});
  @override
  ConsumerState<PushPreferencesScreen> createState() =>
      _PushPreferencesState();
}

class _PushPreferencesState
    extends ConsumerState<PushPreferencesScreen> {
  bool _loading = true;
  Object? _error;
  bool _enabled = true;
  bool _companyEnabled = true;
  bool _platformEnabled = true;
  Map<String, bool> _categories = {};
  Map<String, String> _labels = {};

  @override
  void initState() {
    super.initState();
    _load();
    ref.read(pushServiceProvider).refreshPermission();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await ref
          .read(apiClientProvider)
          .get('/api/v1/my/push-tokens/preferences');
      if (!mounted) return;
      final map = (data as Map).cast<String, dynamic>();
      setState(() {
        _enabled = map['enabled'] == true;
        _companyEnabled = map['company_enabled'] == true;
        _platformEnabled = map['platform_enabled'] == true;
        _categories = ((map['categories'] as Map?) ?? {})
            .map((k, v) => MapEntry(k.toString(), v == true));
        _labels = ((map['category_labels'] as Map?) ?? {})
            .map((k, v) => MapEntry(k.toString(), v.toString()));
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

  Future<void> _save(Map<String, dynamic> body,
      void Function() rollback) async {
    hapticLight();
    try {
      await ref.read(apiClientProvider).put(
          '/api/v1/my/push-tokens/preferences',
          body: body);
    } catch (_) {
      if (!mounted) return;
      setState(rollback);
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تعذّر حفظ الإعداد — حاول مرة أخرى.')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final permission = ref.watch(pushPermissionProvider);
    final firebaseReady = ref.watch(firebaseReadyProvider);
    final role = ref.watch(authProvider).valueOrNull?.activeRole;
    final canManageCompany =
        role == 'owner' || role == 'admin' || role == 'ceo';
    return RefreshIndicator(
      color: BrandColors.emerald600,
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 32),
        children: [
          if (!firebaseReady)
            const _StatusBanner(
              icon: Icons.cloud_off_outlined,
              text: 'إشعارات الموبايل غير مفعّلة في هذه النسخة بعد '
                  '(ملفات Firebase غير مضمّنة في البناء). '
                  'الجرس داخل التطبيق يعمل كالمعتاد.',
            ),
          if (firebaseReady && permission == 'denied')
            const _StatusBanner(
              icon: Icons.notifications_off_outlined,
              text: 'إذن الإشعارات مرفوض من إعدادات الموبايل — '
                  'فعّله من إعدادات النظام ← التطبيقات ← مرصود '
                  '← الإشعارات، ثم ارجع هنا.',
            ),
          if (!_platformEnabled)
            const _StatusBanner(
              icon: Icons.pause_circle_outline,
              text: 'إشعارات الموبايل موقوفة حاليًا من إدارة '
                  'المنصة. الجرس داخل التطبيق يعمل كالمعتاد.',
            ),
          if (_platformEnabled && !_companyEnabled)
            const _StatusBanner(
              icon: Icons.business_outlined,
              text: 'إشعارات الموبايل موقوفة لإعدادات هذه الشركة.',
            ),
          if (_loading)
            const SkeletonList(rows: 4)
          else if (_error != null)
            ErrorCard(error: _error, onRetry: _load)
          else ...[
            SectionCard(
              title: 'إشعارات الموبايل',
              icon: Icons.notifications_active_outlined,
              subtitle: 'تصلك بصوت فوق الموبايل حتى والتطبيق مقفول. '
                  'إيقافها لا يؤثر على الجرس داخل التطبيق.',
              child: SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('تفعيل إشعارات الموبايل'),
                value: _enabled,
                onChanged: (v) {
                  final previous = _enabled;
                  setState(() => _enabled = v);
                  _save({'enabled': v}, () => _enabled = previous);
                },
              ),
            ),
            const SizedBox(height: 14),
            SectionCard(
              title: 'أنواع الإشعارات',
              icon: Icons.tune_outlined,
              subtitle: 'اختر ما يصلك على الموبايل؛ الباقي يظل '
                  'في الجرس داخل التطبيق.',
              child: Column(
                children: [
                  for (final entry in _labels.entries)
                    SwitchListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Text(entry.value),
                      value: _categories[entry.key] ?? true,
                      onChanged: !_enabled
                          ? null
                          : (v) {
                              final previous =
                                  _categories[entry.key] ?? true;
                              setState(
                                  () => _categories[entry.key] = v);
                              _save({
                                'categories': {entry.key: v}
                              }, () =>
                                  _categories[entry.key] = previous);
                            },
                    ),
                ],
              ),
            ),
            if (canManageCompany) ...[
              const SizedBox(height: 14),
              SectionCard(
                title: 'إعداد الشركة',
                icon: Icons.business_outlined,
                subtitle: 'يسري على كل أعضاء الشركة الحالية.',
                child: SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text(
                      'تفعيل إشعارات الموبايل للشركة'),
                  value: _companyEnabled,
                  onChanged: (v) {
                    final previous = _companyEnabled;
                    setState(() => _companyEnabled = v);
                    _save({'company_enabled': v},
                        () => _companyEnabled = previous);
                  },
                ),
              ),
            ],
          ],
        ],
      ),
    );
  }
}

class _StatusBanner extends StatelessWidget {
  final IconData icon;
  final String text;
  const _StatusBanner({required this.icon, required this.text});

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: BrandColors.amber50,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: BrandColors.amber700),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: BrandColors.amber700, size: 20),
          const SizedBox(width: 10),
          Expanded(
            child: Text(text,
                style: const TextStyle(
                    color: BrandColors.slate700, height: 1.6)),
          ),
        ],
      ),
    );
  }
}
