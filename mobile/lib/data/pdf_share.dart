// MARSOUD-MOBILE-UX18-01 (item 18, 2026-12-18) — download a
// PDF from the authenticated API and hand it to the OS share
// sheet (save / WhatsApp / mail). The caller confirms first
// (external-share guard); this helper only fetches + shares.
// The file lives in the app temp dir — never a public link.
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

import 'api_client.dart';

Future<void> sharePdfFromApi(
  BuildContext context,
  ApiClient api, {
  required String path,
  required String filename,
  required String shareText,
}) async {
  final messenger = ScaffoldMessenger.of(context);
  try {
    final r = await api.raw<List<int>>(
      path,
      responseType: ResponseType.bytes,
    );
    final bytes = r.data ?? const <int>[];
    if (bytes.isEmpty) {
      messenger.showSnackBar(const SnackBar(
          content: Text('الملف فارغ — حاول مرة أخرى.')));
      return;
    }
    final dir = await getTemporaryDirectory();
    final file = File('${dir.path}/$filename');
    await file.writeAsBytes(bytes, flush: true);
    await SharePlus.instance.share(ShareParams(
      files: [XFile(file.path, mimeType: 'application/pdf')],
      text: shareText,
      subject: shareText,
    ));
  } on ApiException catch (e) {
    messenger.showSnackBar(SnackBar(content: Text(e.userMessage)));
  } catch (_) {
    messenger.showSnackBar(const SnackBar(
        content: Text('تعذّر تجهيز ملف PDF، حاول مرة أخرى.')));
  }
}

/// Confirm-before-external-share dialog (standing guard):
/// shows exactly what will leave the app.
Future<bool> confirmSharePdf(
  BuildContext context, {
  required String title,
  required String summary,
}) async {
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      scrollable: true,
      title: Text(title),
      content: Text(
        '$summary\n\nستفتح قائمة مشاركة الجهاز لتختار بنفسك '
        'أين يذهب الملف (حفظ، واتساب، بريد…). '
        'لن يُرسل شيء تلقائيًا.',
        style: const TextStyle(height: 1.7),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(ctx, false),
          child: const Text('تراجع'),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(ctx, true),
          child: const Text('مشاركة PDF'),
        ),
      ],
    ),
  );
  return ok == true;
}
