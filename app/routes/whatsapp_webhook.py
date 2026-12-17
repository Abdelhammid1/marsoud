"""MARSOUD-WHATSAPP-FOUNDATION-01 (Abdelhamid 2026-12-17) — Meta
WhatsApp webhook receiver.

GET  = hub.challenge verification against the number's verify token.
POST = signed events only: X-Hub-Signature-256 (HMAC-SHA256 over the
raw body with the company's app secret) is MANDATORY — a missing app
secret or bad signature is refused, never silently accepted. The
company/number is resolved from the secret in the path, then the
payload's phone_number_id must match that number.
"""
import json

from flask import Blueprint, abort, jsonify, request

from app import db

bp = Blueprint("whatsapp_webhook", __name__,
               url_prefix="/whatsapp/webhook")


def _integration_or_404(secret):
    from app.models import WhatsAppIntegration
    integration = WhatsAppIntegration.query.filter_by(
        webhook_secret=secret).first()
    if integration is None:
        abort(404)
    return integration


@bp.route("/<secret>", methods=["GET", "POST"])
def webhook(secret):
    import hmac as _hmac

    from app.models import WhatsAppWebhookEvent
    from app.services.whatsapp_foundation import (
        process_payload, verify_signature)

    integration = _integration_or_404(secret)

    if request.method == "GET":
        mode = request.args.get("hub.mode")
        token = request.args.get("hub.verify_token") or ""
        challenge = request.args.get("hub.challenge") or ""
        expected = integration.webhook_verify_token or ""
        if mode == "subscribe" and expected and token and \
                _hmac.compare_digest(token, expected):
            return challenge, 200, {
                "Content-Type": "text/plain; charset=utf-8"}
        return "Forbidden", 403

    raw_body = request.get_data() or b""
    signature = request.headers.get("X-Hub-Signature-256") or ""
    if not verify_signature(integration, raw_body, signature):
        db.session.add(WhatsAppWebhookEvent(
            company_id=integration.company_id,
            integration_id=integration.id,
            event_type="rejected_signature",
            payload=None, status="rejected",
            error="invalid or missing X-Hub-Signature-256"))
        db.session.commit()
        return jsonify({"ok": False,
                        "error": "invalid_signature"}), 401

    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return jsonify({"ok": False, "error": "invalid_json"}), 400

    event = WhatsAppWebhookEvent(
        company_id=integration.company_id,
        integration_id=integration.id,
        event_type=str(payload.get("object") or "whatsapp")[:60],
        payload=raw_body.decode("utf-8", "replace")[:50000],
        status="received")
    db.session.add(event)
    db.session.commit()
    try:
        stats = process_payload(integration, payload)
        from datetime import datetime
        event.status = "processed"
        event.processed_at = datetime.utcnow()
        db.session.commit()
    except Exception as exc:  # keep the raw event for replay
        db.session.rollback()
        event = db.session.get(WhatsAppWebhookEvent, event.id)
        if event is not None:
            event.status = "failed"
            event.error = str(exc)[:500]
            db.session.commit()
        return jsonify({"ok": False, "error": "processing_failed"}), 500
    return jsonify({"ok": True, **stats}), 200
