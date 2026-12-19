// MARSOUD-MOBILE-FLUTTER — login screen.
//
// MARSOUD-MOBILE-DESIGN-PREVIEW-01 (2026-09-29) — visual layout
// swapped to the Stitch-generated design (white bg, emerald shield
// mark, Cairo headings, fill-tinted inputs, emerald primary CTA).
// All the real behaviour is preserved:
//   · authRepositoryProvider.login() → authProvider.setSession()
//   · FCM token registration after login (fire-and-forget)
//   · terms_acceptance_required → ReacceptTermsScreen push
//   · humanised error messages via _humanize()
//   · forgot-password bottom sheet pointing at the web reset flow
//   · device label attached to the login for the session record
import 'dart:async';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';   // kDebugMode + debugPrint
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/env.dart';
import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_repository.dart';
import '../../data/auth_state.dart';
import '../../data/push_service.dart';
import 'reaccept_terms_screen.dart';

class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen> {
  final _emailCtrl = TextEditingController();
  final _passCtrl = TextEditingController();
  bool _submitting = false;
  String? _error;
  bool _showPassword = false;

  @override
  void dispose() {
    _emailCtrl.dispose();
    _passCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_submitting) return;
    final email = _emailCtrl.text.trim();
    final pw = _passCtrl.text;
    if (email.isEmpty || pw.isEmpty) {
      setState(() => _error = 'أدخل البريد وكلمة السر.');
      return;
    }
    if (!email.contains('@') || !email.contains('.')) {
      setState(() => _error = 'صيغة البريد الإلكتروني غير صحيحة.');
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      final repo = ref.read(authRepositoryProvider);
      final session = await repo.login(
        email: _emailCtrl.text,
        password: _passCtrl.text,
        deviceName: _deviceLabel(),
      );
      await ref.read(authProvider.notifier).setSession(session);
      unawaited(ref.read(pushServiceProvider).onLogin());
    } on ApiException catch (e) {
      if (e.message == 'terms_acceptance_required' && mounted) {
        final ok = await Navigator.of(context).push<bool>(
          MaterialPageRoute(
            builder: (_) => ReacceptTermsScreen(
              email: _emailCtrl.text.trim(),
              password: _passCtrl.text,
              deviceLabel: _deviceLabel(),
            ),
          ),
        );
        if (ok == true) return;
      }
      setState(() => _error = _humanize(e));
    } catch (e) {
      // Non-API failure (local storage/parse): never blame the
      // internet for it — network failures arrive as ApiException
      // status 0 above (MARSOUD-MOBILE-LOGIN-STORAGE-01).
      if (kDebugMode) debugPrint('[login] $e');
      setState(() => _error =
          'حدث خطأ غير متوقع أثناء تسجيل الدخول — حاول مرة أخرى.');
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  String _humanize(ApiException e) {
    switch (e.message) {
      case 'missing_credentials':
        return 'أدخل البريد وكلمة السر.';
      case 'invalid_credentials':
        return 'البريد أو كلمة السر غير صحيحة.';
      case 'rate_limited':
        final sec = (e.body is Map)
            ? (e.body['retry_after_seconds'] ?? '?')
            : '?';
        return 'محاولات كثيرة — انتظر $sec ثانية.';
      case 'account_locked':
        final min = (e.body is Map)
            ? (e.body['retry_after_minutes'] ?? '?')
            : '?';
        return 'حسابك مقفل مؤقتاً — حاول بعد $min دقيقة.';
      case 'account_inactive':
        return 'حسابك غير مفعّل — تواصل مع مالك الشركة.';
      case 'no_companies':
      case 'all_companies_suspended':
        return 'لا توجد شركة نشطة مرتبطة بحسابك.';
      case 'email_verification_required':
        return 'يجب تفعيل بريدك الإلكتروني أولاً — افتح تطبيق مرصود من المتصفح لإكمال التفعيل.';
      case 'terms_acceptance_required':
        return 'لم يتم قبول الشروط. لتسجيل الدخول لازم تقبل الشروط المحدّثة.';
      case 'plan_selection_required':
        return 'يجب اختيار باقة اشتراك — افتح تطبيق مرصود من المتصفح لاختيارها.';
      default:
        return e.userMessage;
    }
  }

  Future<void> _openForgotPasswordSheet() async {
    final base = Env.webBaseUrl;
    final url = base.isEmpty
        ? '/forgot-password'
        : '${base.replaceAll(RegExp(r"/+\$"), "")}/forgot-password';
    if (!mounted) return;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => Directionality(
        textDirection: TextDirection.rtl,
        child: Padding(
          padding: EdgeInsets.only(
            left: 20, right: 20, top: 20,
            bottom: 20 + MediaQuery.of(ctx).viewInsets.bottom,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'استعادة كلمة السر',
                textAlign: TextAlign.center,
                style: TextStyle(                  color: Color(0xFF0A2540),
                  fontWeight: FontWeight.w800,
                  fontSize: 18,
                ),
              ),
              const SizedBox(height: 12),
              const Text(
                'استعادة كلمة السر متاحة حالياً من متصفح الويب فقط. '
                'افتح الرابط التالي من المتصفح، أدخل بريدك، وستصلك '
                'رسالة بتفعيل كلمة سر جديدة:',
                textAlign: TextAlign.center,
                style: TextStyle(                  color: Color(0xFF64748B),
                  fontSize: 13,
                  height: 1.7,
                ),
              ),
              const SizedBox(height: 14),
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: const Color(0xFFF1F5F9),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: SelectableText(
                  url,
                  textDirection: TextDirection.ltr,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: Color(0xFF0A2540),
                    fontFamily: 'Rubik',
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              const SizedBox(height: 8),
              const Text(
                'يمكنك الضغط طويلاً على الرابط لنسخه.',
                textAlign: TextAlign.center,
                style: TextStyle(                  color: Color(0xFF94A3B8),
                  fontSize: 11,
                ),
              ),
              const SizedBox(height: 16),
              ElevatedButton(
                onPressed: () => Navigator.of(ctx).pop(),
                style: ElevatedButton.styleFrom(
                  backgroundColor: const Color(0xFF059669),
                  minimumSize: const Size.fromHeight(48),
                  shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(12)),
                ),
                child: const Text(
                  'تم',
                  style: TextStyle(                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: Colors.white,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  String _deviceLabel() {
    try {
      final s =
          '${Platform.operatingSystem}-${Platform.operatingSystemVersion}';
      final end = s.length < 40 ? s.length : 40;
      return s.substring(0, end);
    } catch (_) {
      return 'unknown';
    }
  }

  // MARSOUD-MOBILE-TRIAL2-20261219 — one input style for both
  // fields: comfortable height, clear focus ring, no overflow
  // with enlarged system text.
  InputDecoration _fieldDecoration({
    String? hintText,
    required IconData icon,
    Widget? suffixIcon,
  }) {
    OutlineInputBorder border(Color color, [double width = 1]) =>
        OutlineInputBorder(
          borderRadius: BorderRadius.circular(14),
          borderSide: BorderSide(color: color, width: width),
        );
    return InputDecoration(
      hintText: hintText,
      hintStyle:
          const TextStyle(fontSize: 13, color: BrandColors.slate400),
      prefixIcon: Icon(icon, size: 20, color: BrandColors.slate500),
      suffixIcon: suffixIcon,
      filled: true,
      fillColor: BrandColors.slate50,
      contentPadding:
          const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
      border: border(BrandColors.slate200),
      enabledBorder: border(BrandColors.slate200),
      focusedBorder: border(BrandColors.emerald500, 1.5),
    );
  }

  Widget _fieldLabel(String text) => Text(
        text,
        style: const TextStyle(
          fontSize: 13,
          fontWeight: FontWeight.w700,
          color: BrandColors.navy900,
        ),
      );

  @override
  Widget build(BuildContext context) {
    return Directionality(
      textDirection: TextDirection.rtl,
      child: Scaffold(
        // MARSOUD-MOBILE-TRIAL2-20261219 — login rebuilt to sit
        // centred and calm on any phone: soft Marsoud ground,
        // one white card capped at a readable width, vertically
        // centred when it fits and scrollable when the keyboard
        // or enlarged text needs the room. No welcome line.
        backgroundColor: const Color(0xFFF6FAF8),
        body: SafeArea(
          child: LayoutBuilder(
            builder: (context, constraints) {
              final narrow = constraints.maxWidth < 360;
              final pagePadding = narrow ? 16.0 : 24.0;
              return SingleChildScrollView(
                keyboardDismissBehavior:
                    ScrollViewKeyboardDismissBehavior.onDrag,
                child: ConstrainedBox(
                  constraints:
                      BoxConstraints(minHeight: constraints.maxHeight),
                  child: Center(
                    child: Padding(
                      padding: EdgeInsets.symmetric(
                          horizontal: pagePadding, vertical: 24),
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(maxWidth: 430),
                        // ب6 — one AutofillGroup so the OS offers
                        // the saved email+password pair together.
                        // Credentials are never drafted locally.
                        child: AutofillGroup(
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            crossAxisAlignment:
                                CrossAxisAlignment.stretch,
                            children: [
                              Container(
                                padding: EdgeInsets.symmetric(
                                    horizontal: narrow ? 20 : 28,
                                    vertical: 28),
                                decoration: BoxDecoration(
                                  color: Colors.white,
                                  borderRadius:
                                      BorderRadius.circular(24),
                                  border: Border.all(
                                      color: BrandColors.slate200),
                                  boxShadow: [
                                    BoxShadow(
                                      color: BrandColors.navy900
                                          .withValues(alpha: 0.06),
                                      blurRadius: 24,
                                      offset: const Offset(0, 8),
                                    ),
                                  ],
                                ),
                                child: Column(
                                  crossAxisAlignment:
                                      CrossAxisAlignment.stretch,
                                  children: [
                                    // Real Marsoud logo, centred,
                                    // green mark on a light plate
                                    // so it stays clearly visible.
                                    Align(
                                      alignment: Alignment.center,
                                      child: Container(
                                        width: 76,
                                        height: 76,
                                        decoration: BoxDecoration(
                                          color: BrandColors.emerald50,
                                          borderRadius:
                                              BorderRadius.circular(20),
                                          border: Border.all(
                                              color:
                                                  BrandColors.emerald100),
                                        ),
                                        alignment: Alignment.center,
                                        child: Image.asset(
                                          'assets/images/logo.png',
                                          width: 54,
                                          height: 54,
                                          fit: BoxFit.contain,
                                          errorBuilder:
                                              (_, __, ___) => const Text(
                                            'م',
                                            style: TextStyle(
                                              color:
                                                  BrandColors.emerald600,
                                              fontSize: 34,
                                              fontWeight: FontWeight.w900,
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                    const SizedBox(height: 16),
                                    const Text(
                                      'مرصود',
                                      textAlign: TextAlign.center,
                                      style: TextStyle(
                                        fontSize: 22,
                                        fontWeight: FontWeight.w900,
                                        color: BrandColors.navy900,
                                      ),
                                    ),
                                    const SizedBox(height: 4),
                                    const Text(
                                      'تسجيل الدخول',
                                      textAlign: TextAlign.center,
                                      style: TextStyle(
                                        fontSize: 15,
                                        fontWeight: FontWeight.w600,
                                        color: BrandColors.slate500,
                                      ),
                                    ),
                                    const SizedBox(height: 26),
                                    if (_error != null) ...[
                                      Container(
                                        padding:
                                            const EdgeInsets.all(14),
                                        decoration: BoxDecoration(
                                          color:
                                              const Color(0xFFFEE2E2),
                                          borderRadius:
                                              BorderRadius.circular(12),
                                          border: Border.all(
                                              color:
                                                  const Color(0xFFFECACA)),
                                        ),
                                        child: Row(
                                          children: [
                                            const Icon(
                                                Icons.error_outline,
                                                color: BrandColors.red500,
                                                size: 20),
                                            const SizedBox(width: 10),
                                            Expanded(
                                              child: Text(
                                                _error!,
                                                style: const TextStyle(
                                                  color:
                                                      BrandColors.red700,
                                                  fontWeight:
                                                      FontWeight.w600,
                                                  fontSize: 13,
                                                  height: 1.5,
                                                ),
                                              ),
                                            ),
                                          ],
                                        ),
                                      ),
                                      const SizedBox(height: 20),
                                    ],
                                    _fieldLabel('البريد الإلكتروني'),
                                    const SizedBox(height: 8),
                                    Directionality(
                                      textDirection: TextDirection.ltr,
                                      child: TextFormField(
                                        controller: _emailCtrl,
                                        keyboardType:
                                            TextInputType.emailAddress,
                                        autofillHints: const [
                                          AutofillHints.email
                                        ],
                                        textInputAction:
                                            TextInputAction.next,
                                        textAlign: TextAlign.left,
                                        style:
                                            const TextStyle(fontSize: 14),
                                        decoration: _fieldDecoration(
                                          hintText: 'you@company.com',
                                          icon: Icons
                                              .alternate_email_rounded,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(height: 18),
                                    _fieldLabel('كلمة المرور'),
                                    const SizedBox(height: 8),
                                    TextFormField(
                                      controller: _passCtrl,
                                      obscureText: !_showPassword,
                                      autofillHints: const [
                                        AutofillHints.password
                                      ],
                                      textInputAction:
                                          TextInputAction.done,
                                      onFieldSubmitted: (_) => _submit(),
                                      style:
                                          const TextStyle(fontSize: 14),
                                      decoration: _fieldDecoration(
                                        icon: Icons.lock_outline_rounded,
                                        suffixIcon: IconButton(
                                          icon: Icon(
                                              _showPassword
                                                  ? Icons
                                                      .visibility_off_outlined
                                                  : Icons
                                                      .visibility_outlined,
                                              size: 20,
                                              color:
                                                  BrandColors.slate500),
                                          onPressed: () => setState(() =>
                                              _showPassword =
                                                  !_showPassword),
                                        ),
                                      ),
                                    ),
                                    const SizedBox(height: 6),
                                    Align(
                                      alignment: Alignment.centerLeft,
                                      child: TextButton(
                                        onPressed: _submitting
                                            ? null
                                            : _openForgotPasswordSheet,
                                        child: const Text(
                                          'نسيت كلمة السر؟',
                                          style: TextStyle(
                                            fontSize: 13,
                                            fontWeight: FontWeight.w600,
                                            color: BrandColors.emerald600,
                                          ),
                                        ),
                                      ),
                                    ),
                                    const SizedBox(height: 10),
                                    ElevatedButton(
                                      onPressed:
                                          _submitting ? null : _submit,
                                      style: ElevatedButton.styleFrom(
                                        backgroundColor:
                                            BrandColors.emerald600,
                                        disabledBackgroundColor:
                                            BrandColors.slate400,
                                        minimumSize:
                                            const Size.fromHeight(52),
                                        shape: RoundedRectangleBorder(
                                            borderRadius:
                                                BorderRadius.circular(14)),
                                      ),
                                      child: _submitting
                                          ? const SizedBox(
                                              height: 22,
                                              width: 22,
                                              child:
                                                  CircularProgressIndicator(
                                                strokeWidth: 2.5,
                                                valueColor:
                                                    AlwaysStoppedAnimation<
                                                        Color>(Colors.white),
                                              ),
                                            )
                                          : const Text(
                                              'تسجيل الدخول',
                                              style: TextStyle(
                                                fontSize: 15,
                                                fontWeight: FontWeight.w700,
                                                color: Colors.white,
                                              ),
                                            ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(height: 20),
                              const Text(
                                'نظام إدارة أعمال متكامل للشركات',
                                textAlign: TextAlign.center,
                                style: TextStyle(
                                  color: BrandColors.slate400,
                                  fontSize: 12,
                                ),
                              ),
                            ],
                          ),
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
