// MARSOUD-MOBILE-FOUNDATION-CRM-01 — one clickable card grammar
// for home / CRM / more. Every card must lead somewhere real:
// a live screen or an honest guided module screen. No dead cards.
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../app/env.dart';
import '../app/theme.dart';

class ModuleCard extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final VoidCallback onTap;
  final String? badge;
  const ModuleCard({
    super.key,
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.onTap,
    this.badge,
  });

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(16),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(16),
        child: Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            border: Border.all(color: BrandColors.slate200),
            borderRadius: BorderRadius.circular(16),
          ),
          child: Row(
            children: [
              Container(
                width: 44,
                height: 44,
                decoration: BoxDecoration(
                  color: BrandColors.emerald50,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(icon, color: BrandColors.emerald700, size: 23),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Flexible(
                          child: Text(title,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                color: BrandColors.navy900,
                                fontWeight: FontWeight.w800,
                                fontSize: 14.5,
                              )),
                        ),
                        if (badge != null) ...[
                          const SizedBox(width: 8),
                          Container(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 8, vertical: 2),
                            decoration: BoxDecoration(
                              color: BrandColors.blue100,
                              borderRadius: BorderRadius.circular(999),
                            ),
                            child: Text(badge!,
                                style: const TextStyle(
                                  color: BrandColors.blue700,
                                  fontSize: 10.5,
                                  fontWeight: FontWeight.w700,
                                )),
                          ),
                        ],
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(subtitle,
                        style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 12,
                          height: 1.5,
                        )),
                  ],
                ),
              ),
              const Icon(Icons.chevron_left,
                  color: BrandColors.slate400, size: 20),
            ],
          ),
        ),
      ),
    );
  }
}

/// Developer footer — «تطوير منصتي». The word منصتي opens the
/// tracked Manasety-for-business link supplied by the owner at
/// build time (Env.manasetyBusinessUrl). Until he supplies it the
/// tap explains honestly instead of opening an invented URL.
class DeveloperFooter extends StatelessWidget {
  const DeveloperFooter({super.key});

  Future<void> _open(BuildContext context) async {
    final url = Env.manasetyBusinessUrl.trim();
    if (url.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('رابط منصتي للأعمال سيُفعّل قريبًا.'),
        ),
      );
      return;
    }
    final uri = Uri.tryParse(url);
    if (uri == null || !await launchUrl(uri, mode: LaunchMode.externalApplication)) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تعذّر فتح رابط منصتي.')),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 18),
      child: Center(
        child: Wrap(
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            const Text('تطوير ',
                style: TextStyle(
                  color: BrandColors.slate500,
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                )),
            InkWell(
              onTap: () => _open(context),
              borderRadius: BorderRadius.circular(6),
              child: const Padding(
                padding: EdgeInsets.symmetric(horizontal: 2, vertical: 4),
                child: Text('منصتي',
                    style: TextStyle(
                      color: BrandColors.emerald700,
                      fontSize: 12.5,
                      fontWeight: FontWeight.w800,
                      decoration: TextDecoration.underline,
                    )),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
