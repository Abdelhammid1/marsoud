"""MARSOUD-WHATSAPP-FOUNDATION-01 (Abdelhamid 2026-12-17) — WhatsApp
batch 1: foundation + receiving.

- whatsapp_integrations: several numbers/WABAs per company (unique
  company_id dropped), waba_id, encrypted access_token/app_secret
  (plaintext token migrated + cleared here using the same Fernet key
  derivation as services/crypto from FLASK_SECRET_KEY), webhook
  secret + verify token (generated per existing row, rotatable),
  number quality/limit, auto-create-lead, retention (24m default),
  rate caps, source_system routing field.
- New: whatsapp_conversations / whatsapp_messages (idempotent wamid)
  / whatsapp_webhook_events / whatsapp_opt_logs /
  whatsapp_blocked_numbers / whatsapp_audit_events.
- companies.whatsapp_superadmin_disabled kill switch.
- Plan backfill: whatsapp module + settings subitem for Growth/Pro
  (Abdelhamid's decision; Starter untouched). NULL subitem lists
  already allow everything.

Revision ID: p137_whatsapp_foundation
Revises: p136_client_portal_unified
"""
import base64
import hashlib
import json
import os
import secrets as _secrets

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String, Text

revision = "p137_whatsapp_foundation"
down_revision = "p136_client_portal_unified"
branch_labels = None
depends_on = None


def _encrypt(plain):
    from cryptography.fernet import Fernet
    sk = os.environ.get("FLASK_SECRET_KEY", "dev-secret-change-me")
    key = base64.urlsafe_b64encode(
        hashlib.sha256(sk.encode()).digest())
    return Fernet(key).encrypt(plain.encode("utf-8"))


def upgrade():
    # Several numbers per company: drop the unique company index.
    try:
        op.drop_index("ix_whatsapp_integrations_company_id",
                      table_name="whatsapp_integrations")
    except Exception:
        pass
    with op.batch_alter_table("whatsapp_integrations") as batch:
        batch.add_column(sa.Column("label", String(80), nullable=True))
        batch.add_column(sa.Column(
            "source_system", String(40), nullable=False,
            server_default="marsoud"))
        batch.add_column(sa.Column(
            "is_default", Boolean(), nullable=False,
            server_default=sa.false()))
        batch.add_column(sa.Column(
            "display_phone_number", String(32), nullable=True))
        batch.add_column(sa.Column("waba_id", String(64),
                                   nullable=True))
        batch.add_column(sa.Column("access_token_enc",
                                   sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column("app_secret_enc",
                                   sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column("webhook_secret", String(80),
                                   nullable=True))
        batch.add_column(sa.Column("webhook_verify_token", String(80),
                                   nullable=True))
        batch.add_column(sa.Column("quality_rating", String(16),
                                   nullable=True))
        batch.add_column(sa.Column("messaging_limit_tier", String(24),
                                   nullable=True))
        batch.add_column(sa.Column("quality_checked_at", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column("last_webhook_at", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column(
            "auto_create_lead", Boolean(), nullable=False,
            server_default=sa.true()))
        batch.add_column(sa.Column(
            "default_assignee_id", Integer(),
            sa.ForeignKey("users.id",
                          name="fk_wa_integration_assignee"),
            nullable=True))
        batch.add_column(sa.Column(
            "retention_months", Integer(), nullable=False,
            server_default="24"))
        batch.add_column(sa.Column(
            "max_per_minute", Integer(), nullable=False,
            server_default="10"))
        batch.add_column(sa.Column("daily_limit", Integer(),
                                   nullable=True))
    op.create_index("ix_whatsapp_integrations_company_id",
                    "whatsapp_integrations", ["company_id"])
    op.create_index("ix_whatsapp_integrations_phone_number_id",
                    "whatsapp_integrations", ["phone_number_id"])
    op.create_index("ix_whatsapp_integrations_waba_id",
                    "whatsapp_integrations", ["waba_id"])
    op.create_index("ix_whatsapp_integrations_source_system",
                    "whatsapp_integrations", ["source_system"])
    op.create_index("ix_whatsapp_integrations_webhook_secret",
                    "whatsapp_integrations", ["webhook_secret"],
                    unique=True)
    # Unique index (not constraint) so SQLite batch-less ALTER works;
    # NULL phone_number_id rows stay distinct on both dialects.
    op.create_index("uq_wa_integration_company_phone_id",
                    "whatsapp_integrations",
                    ["company_id", "phone_number_id"], unique=True)

    # Encrypt + clear plaintext tokens; webhook identity; default.
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT id, access_token FROM whatsapp_integrations")
    ).fetchall()
    for row_id, plain in rows:
        params = {"id": row_id,
                  "secret": _secrets.token_urlsafe(32),
                  "verify": _secrets.token_urlsafe(24)}
        sql = ("UPDATE whatsapp_integrations SET is_default = :t, "
               "webhook_secret = :secret, "
               "webhook_verify_token = :verify")
        params["t"] = True
        if plain:
            sql += ", access_token_enc = :enc, access_token = NULL"
            params["enc"] = _encrypt(plain)
        sql += " WHERE id = :id"
        bind.execute(sa.text(sql), params)

    with op.batch_alter_table("companies") as batch:
        batch.add_column(sa.Column(
            "whatsapp_superadmin_disabled", Boolean(), nullable=False,
            server_default=sa.false()))

    op.create_table(
        "whatsapp_conversations",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("integration_id", Integer(),
                  sa.ForeignKey("whatsapp_integrations.id"),
                  nullable=True),
        sa.Column("wa_id", String(32), nullable=False),
        sa.Column("profile_name", String(150), nullable=True),
        sa.Column("lead_id", Integer(), sa.ForeignKey("leads.id"),
                  nullable=True),
        sa.Column("customer_id", Integer(),
                  sa.ForeignKey("customers.id"), nullable=True),
        sa.Column("assigned_to_id", Integer(),
                  sa.ForeignKey("users.id"), nullable=True),
        sa.Column("status", String(20), nullable=False,
                  server_default="open"),
        sa.Column("referral_source_id", String(80), nullable=True),
        sa.Column("referral_source_type", String(40), nullable=True),
        sa.Column("referral_headline", String(300), nullable=True),
        sa.Column("referral_body", Text(), nullable=True),
        sa.Column("referral_url", Text(), nullable=True),
        sa.Column("referral_campaign", String(200), nullable=True),
        sa.Column("referral_cost", sa.Numeric(15, 2), nullable=True),
        sa.Column("referral_at", DateTime(), nullable=True),
        sa.Column("last_inbound_at", DateTime(), nullable=True),
        sa.Column("last_message_at", DateTime(), nullable=True),
        sa.Column("unread_count", Integer(), nullable=False,
                  server_default="0"),
        sa.Column("opt_out_at", DateTime(), nullable=True),
        sa.Column("is_blocked", Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
        sa.UniqueConstraint(
            "company_id", "integration_id", "wa_id",
            name="uq_wa_conv_company_number_customer"),
    )
    for col in ("company_id", "integration_id", "wa_id", "lead_id",
                "customer_id", "assigned_to_id", "status",
                "last_message_at"):
        op.create_index(f"ix_whatsapp_conversations_{col}",
                        "whatsapp_conversations", [col])

    op.create_table(
        "whatsapp_messages",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("conversation_id", Integer(),
                  sa.ForeignKey("whatsapp_conversations.id",
                                ondelete="CASCADE"),
                  nullable=False),
        sa.Column("integration_id", Integer(),
                  sa.ForeignKey("whatsapp_integrations.id"),
                  nullable=True),
        sa.Column("direction", String(3), nullable=False),
        sa.Column("wamid", String(120), nullable=True),
        sa.Column("msg_type", String(30), nullable=False,
                  server_default="text"),
        sa.Column("body", Text(), nullable=True),
        sa.Column("media_id", String(120), nullable=True),
        sa.Column("media_mime", String(80), nullable=True),
        sa.Column("media_caption", Text(), nullable=True),
        sa.Column("template_name", String(120), nullable=True),
        sa.Column("button_id", String(200), nullable=True),
        sa.Column("button_title", String(300), nullable=True),
        sa.Column("context_wamid", String(120), nullable=True),
        sa.Column("status", String(20), nullable=False,
                  server_default="received"),
        sa.Column("status_at", DateTime(), nullable=True),
        sa.Column("error_code", String(40), nullable=True),
        sa.Column("error_message", Text(), nullable=True),
        sa.Column("source", String(20), nullable=False,
                  server_default="webhook"),
        sa.Column("sent_by_id", Integer(),
                  sa.ForeignKey("users.id"), nullable=True),
        sa.Column("referral_json", Text(), nullable=True),
        sa.Column("raw_payload", Text(), nullable=True),
        sa.Column("wa_timestamp", DateTime(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.UniqueConstraint("company_id", "wamid",
                            name="uq_wa_msg_company_wamid"),
    )
    for col in ("company_id", "conversation_id", "integration_id",
                "direction", "wamid", "status", "created_at"):
        op.create_index(f"ix_whatsapp_messages_{col}",
                        "whatsapp_messages", [col])

    op.create_table(
        "whatsapp_webhook_events",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=True),
        sa.Column("integration_id", Integer(),
                  sa.ForeignKey("whatsapp_integrations.id"),
                  nullable=True),
        sa.Column("event_type", String(60), nullable=True),
        sa.Column("payload", Text(), nullable=True),
        sa.Column("status", String(20), nullable=False,
                  server_default="received"),
        sa.Column("error", Text(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("processed_at", DateTime(), nullable=True),
    )
    for col in ("company_id", "integration_id", "event_type",
                "status", "created_at"):
        op.create_index(f"ix_whatsapp_webhook_events_{col}",
                        "whatsapp_webhook_events", [col])

    op.create_table(
        "whatsapp_opt_logs",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("conversation_id", Integer(),
                  sa.ForeignKey("whatsapp_conversations.id"),
                  nullable=True),
        sa.Column("wa_id", String(32), nullable=False),
        sa.Column("action", String(10), nullable=False),
        sa.Column("source", String(30), nullable=False,
                  server_default="keyword"),
        sa.Column("detail", String(300), nullable=True),
        sa.Column("actor_id", Integer(), sa.ForeignKey("users.id"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    )
    for col in ("company_id", "conversation_id", "wa_id",
                "created_at"):
        op.create_index(f"ix_whatsapp_opt_logs_{col}",
                        "whatsapp_opt_logs", [col])

    op.create_table(
        "whatsapp_blocked_numbers",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("wa_id", String(32), nullable=False),
        sa.Column("reason", String(300), nullable=True),
        sa.Column("source", String(30), nullable=False,
                  server_default="manual"),
        sa.Column("blocked_by_id", Integer(),
                  sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.UniqueConstraint("company_id", "wa_id",
                            name="uq_wa_blocked_company_number"),
    )
    op.create_index("ix_whatsapp_blocked_numbers_company_id",
                    "whatsapp_blocked_numbers", ["company_id"])
    op.create_index("ix_whatsapp_blocked_numbers_wa_id",
                    "whatsapp_blocked_numbers", ["wa_id"])

    op.create_table(
        "whatsapp_audit_events",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=True),
        sa.Column("integration_id", Integer(),
                  sa.ForeignKey("whatsapp_integrations.id"),
                  nullable=True),
        sa.Column("actor_id", Integer(), sa.ForeignKey("users.id"),
                  nullable=True),
        sa.Column("action", String(60), nullable=False),
        sa.Column("detail", String(500), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    )
    for col in ("company_id", "integration_id", "action",
                "created_at"):
        op.create_index(f"ix_whatsapp_audit_events_{col}",
                        "whatsapp_audit_events", [col])

    # Plan backfill: Growth + Pro get the whatsapp module (and the
    # settings subitem where an explicit list already shows CRM).
    rows = bind.execute(sa.text(
        "SELECT id, code, allowed_modules, allowed_subitems "
        "FROM plans")).fetchall()
    for plan_id, code, raw_modules, raw_subitems in rows:
        if (code or "").lower() not in ("growth", "pro",
                                        "professional", "enterprise"):
            continue
        try:
            modules = json.loads(raw_modules or "[]")
        except (ValueError, TypeError):
            modules = []
        changed = {}
        if "whatsapp" not in modules:
            modules.append("whatsapp")
            changed["allowed_modules"] = json.dumps(modules)
        if raw_subitems is not None:
            try:
                items = json.loads(raw_subitems or "[]")
            except (ValueError, TypeError):
                items = []
            if "leads.index" in items and \
                    "settings_whatsapp.index" not in items:
                items.append("settings_whatsapp.index")
                changed["allowed_subitems"] = json.dumps(items)
        for column, value in changed.items():
            bind.execute(
                sa.text(f"UPDATE plans SET {column} = :v "
                        "WHERE id = :id"),
                {"v": value, "id": plan_id})


def downgrade():
    for table in ("whatsapp_audit_events", "whatsapp_blocked_numbers",
                  "whatsapp_opt_logs", "whatsapp_webhook_events",
                  "whatsapp_messages", "whatsapp_conversations"):
        op.drop_table(table)
    with op.batch_alter_table("companies") as batch:
        batch.drop_column("whatsapp_superadmin_disabled")
    op.drop_index("uq_wa_integration_company_phone_id",
                  table_name="whatsapp_integrations")
    for idx in ("ix_whatsapp_integrations_webhook_secret",
                "ix_whatsapp_integrations_source_system",
                "ix_whatsapp_integrations_waba_id",
                "ix_whatsapp_integrations_phone_number_id",
                "ix_whatsapp_integrations_company_id"):
        op.drop_index(idx, table_name="whatsapp_integrations")
    with op.batch_alter_table("whatsapp_integrations") as batch:
        for col in ("daily_limit", "max_per_minute",
                    "retention_months", "default_assignee_id",
                    "auto_create_lead", "last_webhook_at",
                    "quality_checked_at", "messaging_limit_tier",
                    "quality_rating", "webhook_verify_token",
                    "webhook_secret", "app_secret_enc",
                    "access_token_enc", "waba_id",
                    "display_phone_number", "is_default",
                    "source_system", "label"):
            batch.drop_column(col)
    op.create_index("ix_whatsapp_integrations_company_id",
                    "whatsapp_integrations", ["company_id"],
                    unique=True)
