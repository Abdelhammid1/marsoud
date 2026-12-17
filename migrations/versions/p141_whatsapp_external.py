"""MARSOUD-WHATSAPP-EXTERNAL-01 (Abdelhamid 2026-12-17) — WhatsApp
batch 5: external systems + embeddable widget. (p140 was batch 4
smart reply on this stacked branch, so this is p141.)

- companies: whatsapp_external_enabled (master switch, ON by
  default — nothing exists until a system is registered),
  whatsapp_external_superadmin_disabled (platform kill switch the
  company cannot override).
- New: whatsapp_external_systems (per-company registered system,
  source_key routing slug, optional pinned number, webhook URL +
  encrypted signing secret, widget frame-ancestors domains, rate
  cap), whatsapp_external_api_keys (scoped whatsapp:read/send/
  events, SHA-256 hash + prefix only, rotate/revoke),
  whatsapp_external_identities (external customer id ⇄ lead/
  customer/conversation), whatsapp_external_events (signed
  outbound webhook ledger with retry/dead-letter),
  whatsapp_external_api_calls (rate-limit source + audit).
- whatsapp_conversations / whatsapp_messages: external_system_id
  (+ external_customer_id on the conversation) source tagging.
- Plan backfill: whatsapp_external.external_settings subitem
  wherever the batch-4 AI subitem already shows (Growth/Pro).

Revision ID: p141_whatsapp_external
Revises: p140_whatsapp_ai
"""
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String, Text

revision = "p141_whatsapp_external"
down_revision = "p140_whatsapp_ai"
branch_labels = None
depends_on = None


def _fk(table):
    return sa.ForeignKey(f"{table}.id")


def _table(name, columns, indexes=(), uniques=()):
    op.create_table(name, *columns, *uniques)
    for col in indexes:
        op.create_index(f"ix_{name}_{col}", name, [col])


def upgrade():
    op.add_column("companies", sa.Column(
        "whatsapp_external_enabled", Boolean(), nullable=False,
        server_default=sa.true()))
    op.add_column("companies", sa.Column(
        "whatsapp_external_superadmin_disabled", Boolean(),
        nullable=False, server_default=sa.false()))

    _table("whatsapp_external_systems", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("name", String(120), nullable=False),
        sa.Column("source_key", String(40), nullable=False),
        sa.Column("integration_id", Integer(),
                  _fk("whatsapp_integrations"), nullable=True),
        sa.Column("webhook_url", String(500), nullable=True),
        sa.Column("webhook_secret_enc", sa.LargeBinary(),
                  nullable=True),
        sa.Column("allowed_origins", Text(), nullable=True),
        sa.Column("is_enabled", Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("rate_limit_per_minute", Integer(), nullable=False,
                  server_default="60"),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    ], indexes=("company_id", "source_key", "integration_id",
                "is_enabled"),
        uniques=(sa.UniqueConstraint(
            "company_id", "source_key",
            name="uq_wa_ext_system_company_key"),))

    _table("whatsapp_external_api_keys", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("system_id", Integer(), sa.ForeignKey(
            "whatsapp_external_systems.id", ondelete="CASCADE"),
            nullable=False),
        sa.Column("name", String(120), nullable=False),
        sa.Column("key_hash", String(64), nullable=False),
        sa.Column("key_prefix", String(20), nullable=False),
        sa.Column("scopes", Text(), nullable=False,
                  server_default="whatsapp:read"),
        sa.Column("expires_at", DateTime(), nullable=True),
        sa.Column("last_used_at", DateTime(), nullable=True),
        sa.Column("revoked_at", DateTime(), nullable=True),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    ], indexes=("company_id", "system_id"))
    op.create_index("ix_whatsapp_external_api_keys_key_hash",
                    "whatsapp_external_api_keys", ["key_hash"],
                    unique=True)

    _table("whatsapp_external_identities", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("system_id", Integer(), sa.ForeignKey(
            "whatsapp_external_systems.id", ondelete="CASCADE"),
            nullable=False),
        sa.Column("external_customer_id", String(120),
                  nullable=False),
        sa.Column("display_name", String(150), nullable=True),
        sa.Column("wa_id", String(32), nullable=True),
        sa.Column("lead_id", Integer(), _fk("leads"), nullable=True),
        sa.Column("customer_id", Integer(), _fk("customers"),
                  nullable=True),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    ], indexes=("company_id", "system_id", "external_customer_id",
                "wa_id", "lead_id", "customer_id",
                "conversation_id"),
        uniques=(sa.UniqueConstraint(
            "system_id", "external_customer_id",
            name="uq_wa_ext_identity_system_customer"),))

    _table("whatsapp_external_events", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("system_id", Integer(), sa.ForeignKey(
            "whatsapp_external_systems.id", ondelete="CASCADE"),
            nullable=False),
        sa.Column("event_type", String(40), nullable=False),
        sa.Column("payload_json", Text(), nullable=False),
        sa.Column("dedupe_key", String(200), nullable=True),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=True),
        sa.Column("message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=True),
        sa.Column("status", String(16), nullable=False,
                  server_default="pending"),
        sa.Column("attempts", Integer(), nullable=False,
                  server_default="0"),
        sa.Column("max_attempts", Integer(), nullable=False,
                  server_default="5"),
        sa.Column("next_attempt_at", DateTime(), nullable=True),
        sa.Column("response_code", Integer(), nullable=True),
        sa.Column("last_error", Text(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("delivered_at", DateTime(), nullable=True),
    ], indexes=("company_id", "system_id", "event_type",
                "conversation_id", "message_id", "status",
                "next_attempt_at", "created_at"),
        uniques=(sa.UniqueConstraint(
            "system_id", "dedupe_key",
            name="uq_wa_ext_event_system_dedupe"),))

    _table("whatsapp_external_api_calls", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("system_id", Integer(),
                  _fk("whatsapp_external_systems"), nullable=True),
        sa.Column("key_id", Integer(),
                  _fk("whatsapp_external_api_keys"), nullable=True),
        sa.Column("action", String(60), nullable=False),
        sa.Column("status_code", Integer(), nullable=False,
                  server_default="200"),
        sa.Column("detail", String(300), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    ], indexes=("company_id", "system_id", "key_id", "action",
                "created_at"))

    # Batch mode: SQLite cannot ALTER in a FK constraint directly.
    with op.batch_alter_table("whatsapp_conversations") as batch:
        batch.add_column(sa.Column(
            "external_system_id", Integer(),
            sa.ForeignKey("whatsapp_external_systems.id",
                          name="fk_wa_conv_external_system"),
            nullable=True))
        batch.add_column(sa.Column(
            "external_customer_id", String(120), nullable=True))
    op.create_index("ix_whatsapp_conversations_external_system_id",
                    "whatsapp_conversations",
                    ["external_system_id"])
    op.create_index("ix_whatsapp_conversations_external_customer_id",
                    "whatsapp_conversations",
                    ["external_customer_id"])
    with op.batch_alter_table("whatsapp_messages") as batch:
        batch.add_column(sa.Column(
            "external_system_id", Integer(),
            sa.ForeignKey("whatsapp_external_systems.id",
                          name="fk_wa_msg_external_system"),
            nullable=True))
    op.create_index("ix_whatsapp_messages_external_system_id",
                    "whatsapp_messages", ["external_system_id"])

    # Plan backfill: external subitem wherever AI already shows.
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT id, allowed_subitems FROM plans")).fetchall()
    for plan_id, raw_subitems in rows:
        if raw_subitems is None:
            continue
        try:
            items = json.loads(raw_subitems or "[]")
        except (ValueError, TypeError):
            continue
        if "whatsapp_ai.ai_settings" in items and \
                "whatsapp_external.external_settings" not in items:
            items.append("whatsapp_external.external_settings")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    op.drop_index("ix_whatsapp_messages_external_system_id",
                  table_name="whatsapp_messages")
    with op.batch_alter_table("whatsapp_messages") as batch:
        batch.drop_column("external_system_id")
    op.drop_index(
        "ix_whatsapp_conversations_external_customer_id",
        table_name="whatsapp_conversations")
    op.drop_index("ix_whatsapp_conversations_external_system_id",
                  table_name="whatsapp_conversations")
    with op.batch_alter_table("whatsapp_conversations") as batch:
        batch.drop_column("external_customer_id")
        batch.drop_column("external_system_id")
    op.drop_table("whatsapp_external_api_calls")
    op.drop_table("whatsapp_external_events")
    op.drop_table("whatsapp_external_identities")
    op.drop_table("whatsapp_external_api_keys")
    op.drop_table("whatsapp_external_systems")
    for col in ("whatsapp_external_superadmin_disabled",
                "whatsapp_external_enabled"):
        op.drop_column("companies", col)
