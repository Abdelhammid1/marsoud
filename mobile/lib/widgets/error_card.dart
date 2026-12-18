// MARSOUD-MOBILE-LOGIN-500-01 (2026-12-18) — respectful error UI.
// A server/network failure must never surface as Flutter's red
// screen or a raw exception string: plain Arabic, what happened,
// and a retry button.
import 'package:flutter/material.dart';

import '../app/theme.dart';
import '../data/api_client.dart';

/// Human Arabic message for any error thrown by the API layer.
/// MARSOUD-MOBILE-TRIAL-FIXES-01 — single humanizer in api_client
/// so no screen can leak ApiException/EXPIRED/raw codes.
String humanErrorAr(Object? error) =>
    error == null ? 'تعذر تحميل البيانات. حاول مرة أخرى.'
                  : arabicErrorMessage(error);

class ErrorCard extends StatelessWidget {
  final Object? error;
  final VoidCallback? onRetry;
  const ErrorCard({super.key, this.error, this.onRetry});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Icon(Icons.cloud_off_outlined,
              color: BrandColors.slate500, size: 32),
          const SizedBox(height: 8),
          Text(
            humanErrorAr(error),
            textAlign: TextAlign.center,
            style: const TextStyle(
              color: BrandColors.navy900,
              fontSize: 14,
              fontWeight: FontWeight.w600,
            ),
          ),
          if (onRetry != null) ...[
            const SizedBox(height: 12),
            FilledButton.icon(
              onPressed: onRetry,
              icon: const Icon(Icons.refresh),
              label: const Text('إعادة المحاولة'),
            ),
          ],
        ],
      ),
    );
  }
}
