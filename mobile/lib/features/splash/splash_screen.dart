// Shown while AuthNotifier restores the token from secure storage.
//
// MARSOUD-MOBILE-BIOMETRIC-01 (2026-09-17) — the splash also
// consults SharedPreferences on boot for the biometric_enabled
// flag; if true AND a valid session was restored, we flip
// biometricLockedProvider to true so the router's redirect sends
// the user to /lock BEFORE any authenticated screen paints.
//
// MARSOUD-MOBILE-DESIGN-PREVIEW-01 (2026-09-29) — visual layout
// swapped to the Stitch-generated design (navy deep bg + emerald
// shield mark + Cairo headings + emerald spinner).  Auth-restore +
// biometric-lock plumbing is unchanged: this is a UI-only rewrite.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/auth_state.dart';
import '../../data/biometric_service.dart';


class SplashScreen extends ConsumerStatefulWidget {
  const SplashScreen({super.key});
  @override
  ConsumerState<SplashScreen> createState() => _SplashScreenState();
}

class _SplashScreenState extends ConsumerState<SplashScreen>
    with SingleTickerProviderStateMixin {
  bool _checked = false;
  late AnimationController _controller;
  late Animation<double> _fadeAnimation;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1000),
    );
    _fadeAnimation = CurvedAnimation(parent: _controller, curve: Curves.easeIn);
    _controller.forward();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (_checked) return;
      _checked = true;
      // Only lock the app when a session actually exists — a
      // logged-out user hits /login, not /lock. Wait for the
      // restore to actually finish (no fixed splash delay, ب5).
      var auth = ref.read(authProvider);
      while (auth.isLoading && mounted) {
        await Future<void>.delayed(const Duration(milliseconds: 16));
        auth = ref.read(authProvider);
      }
      final session = auth.valueOrNull;
      if (session == null) return;
      final bio = ref.read(biometricServiceProvider);
      final enabled = await bio.isEnabled();
      if (enabled && !bio.isUnlocked && mounted) {
        ref.read(biometricLockedProvider.notifier).state = true;
      }
    });
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Directionality(
      textDirection: TextDirection.rtl,
      child: Scaffold(
        // MARSOUD-MOBILE-TRIAL-20261219 — light splash in the
        // Marsoud identity (Abdelhamid: the dark navy felt heavy).
        // MARSOUD-MOBILE-TRIAL2-20261219 — the green mark sat on
        // an emerald plate and disappeared into it. The plate is
        // now white with an emerald ring/shadow, so the real
        // green logo reads clearly on the light ground — the
        // same presentation as the native launch screens and
        // the web header.
        backgroundColor: const Color(0xFFF6FAF8),
        body: SafeArea(
          child: LayoutBuilder(
            builder: (context, constraints) {
              // Fit small phones and enlarged text: centre when
              // there is room, scroll instead of overflowing
              // when there is not.
              final plate = constraints.maxWidth < 340 ? 104.0 : 116.0;
              return SingleChildScrollView(
                child: ConstrainedBox(
                  constraints:
                      BoxConstraints(minHeight: constraints.maxHeight),
                  child: Center(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 24, vertical: 32),
                      child: FadeTransition(
                        opacity: _fadeAnimation,
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              width: plate,
                              height: plate,
                              decoration: BoxDecoration(
                                color: Colors.white,
                                borderRadius:
                                    BorderRadius.circular(28),
                                border: Border.all(
                                    color: BrandColors.emerald100),
                                boxShadow: [
                                  BoxShadow(
                                    color: BrandColors.emerald500
                                        .withValues(alpha: 0.18),
                                    blurRadius: 28,
                                    offset: const Offset(0, 10),
                                  ),
                                ],
                              ),
                              alignment: Alignment.center,
                              child: Image.asset(
                                'assets/images/logo.png',
                                width: plate * 0.72,
                                height: plate * 0.72,
                                fit: BoxFit.contain,
                                errorBuilder: (_, __, ___) => Text(
                                  'م',
                                  style: TextStyle(
                                    color: BrandColors.emerald600,
                                    fontSize: plate * 0.5,
                                    fontWeight: FontWeight.w900,
                                  ),
                                ),
                              ),
                            ),
                            const SizedBox(height: 24),
                            const Text(
                              'مرصود',
                              textAlign: TextAlign.center,
                              style: TextStyle(
                                fontSize: 32,
                                fontWeight: FontWeight.w900,
                                color: BrandColors.navy900,
                              ),
                            ),
                            const SizedBox(height: 6),
                            const Text(
                              'نظام إدارة الأعمال',
                              textAlign: TextAlign.center,
                              style: TextStyle(
                                fontSize: 14,
                                color: BrandColors.slate500,
                              ),
                            ),
                            const SizedBox(height: 48),
                            const SizedBox(
                              width: 24,
                              height: 24,
                              child: CircularProgressIndicator(
                                strokeWidth: 2.5,
                                valueColor: AlwaysStoppedAnimation<Color>(
                                    BrandColors.emerald500),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              );
            },
          ),
        ),
      ),
    );
  }
}
