// MARSOUD-MOBILE-INVOICES-01 — invoices + collection API.
// Backed by /api/v1/invoices (company-isolated, can_access gated
// server-side). Recording a payment always sends confirm:true
// only after the explicit confirmation dialog in the UI; the
// server refuses undocumented overrides safely.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'realtime_surfaces.dart';
import 'auth_state.dart';

class InvoicesRepository {
  final ApiClient _api;
  InvoicesRepository(this._api);

  Future<Map<String, dynamic>> invoices({
    String filter = 'all',
    String? q,
    int? customerId,
    int limit = 50,
    int offset = 0,
  }) async {
    final v = await _api.getCached('invoices', '/api/v1/invoices', query: {
      'filter': filter,
      'limit': limit,
      'offset': offset,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
      if (customerId != null) 'customer_id': customerId,
    });
    return v;
  }

  Future<Map<String, dynamic>> invoice(int id) =>
      _api.getCached('invoice_$id', '/api/v1/invoices/$id');

  Future<Map<String, dynamic>> recordPayment(
    int invoiceId, {
    required double amount,
    String method = 'cash',
    int? paymentMethodId,
    double? exchangeRate,
    bool notifyCustomer = false,
  }) async {
    // MARSOUD-MOBILE-OFFLINE-01 — a payment is NEVER queued
    // offline; without connection it is refused clearly.
    final v = await _api.postOnlineOnly(
        '/api/v1/invoices/$invoiceId/payments',
        body: {
          'amount': amount,
          'method': method,
          if (paymentMethodId != null)
            'payment_method_id': paymentMethodId,
          if (exchangeRate != null) 'exchange_rate': exchangeRate,
          'notify_customer': notifyCustomer,
          // Explicit confirmation guard: the UI only reaches this
          // call after the user confirms the summary dialog.
          'confirm': true,
        });
    // The detail screen bumps 'invoices' with the merged brief
    // so the list updates its row without a refetch.
    bumpSurfaces(
        [Surfaces.customers, Surfaces.myDay, Surfaces.badges]);
    return v as Map<String, dynamic>;
  }

  // MARSOUD-MOBILE-TRIAL-FIXES-01 (items 13+14) — create invoice
  // (draft or sent) + send a draft, confirm-guarded in the UI.
  Future<Map<String, dynamic>> createOptions() async =>
      (await _api.get('/api/v1/invoices/create-options'))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> createInvoice(
          Map<String, dynamic> body) async =>
      (await _api.postOnlineOnly('/api/v1/invoices', body: body))
          as Map<String, dynamic>;

  /// Item 18 — edit a DRAFT invoice (same form as create);
  /// never queued offline.
  Future<Map<String, dynamic>> updateDraft(
          int invoiceId, Map<String, dynamic> body) async =>
      (await _api.putOnlineOnly('/api/v1/invoices/$invoiceId',
          body: body)) as Map<String, dynamic>;

  /// أ5 — «حفظ وإرسال» a draft in ONE request (PUT with
  /// send+confirm). Safe fallback: an older server that ignores
  /// `send` returns sent:false, and only then do we call the
  /// guarded /send endpoint — never a double send.
  Future<Map<String, dynamic>> updateAndSendDraft(
      int invoiceId, Map<String, dynamic> body,
      {bool emailCustomer = true}) async {
    final r = await updateDraft(invoiceId, {
      ...body,
      'send': true,
      'confirm': true,
      'email_customer': emailCustomer,
    });
    if (r['sent'] == true) return r;
    return sendDraft(invoiceId, emailCustomer: emailCustomer);
  }

  Future<Map<String, dynamic>> sendDraft(int invoiceId,
          {bool emailCustomer = true}) async =>
      (await _api.postOnlineOnly('/api/v1/invoices/$invoiceId/send',
          body: {'confirm': true, 'email_customer': emailCustomer}))
          as Map<String, dynamic>;
}

final invoicesRepoProvider = Provider<InvoicesRepository>(
  (ref) => InvoicesRepository(ref.watch(apiClientProvider)),
);
