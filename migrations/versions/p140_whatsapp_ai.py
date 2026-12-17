"""MARSOUD-WHATSAPP-AI-01 (Abdelhamid 2026-12-17) — WhatsApp
batch 4: smart reply. (p139 was batch 3 automation on this
stacked branch, so this is p140.)

- companies: whatsapp_ai_enabled (master switch, OFF by
  default), whatsapp_ai_superadmin_disabled (platform kill
  switch the company cannot override).
- whatsapp_integrations: per-number ai_enabled/ai_mode
  (draft default/auto/off), instructions, tone, handoff
  keywords + final-price/complaint boundaries, angry
  escalation, lead-stage updates, AI work hours, per-
  conversation + daily reply caps.
- whatsapp_conversations: ai_state (on/paused/handoff) +
  reason, detected language/intent/sentiment/next step,
  reply counter. whatsapp_messages: transcript/image
  summary/language/on-demand translation.
- New: whatsapp_ai_knowledge (company text knowledge, optional
  per-number, source_system routing for a later external
  system), whatsapp_ai_drafts (approval queue + handoff/quota
  ledger, unique per inbound message, token usage).
- Plan backfill: whatsapp_ai.ai_settings subitem wherever the
  batch-3 automation subitem already shows (Growth/Pro).

Revision ID: p140_whatsapp_ai
Revises: p139_whatsapp_automation
"""
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String, Text

revision = "p140_whatsapp_ai"
down_revision = "p139_whatsapp_automation"
branch_labels = None
depends_on = None


def _fk(table):
    return sa.ForeignKey(f"{table}.id")


def upgrade():
    op.add_column("companies", sa.Column(
        "whatsapp_ai_enabled", Boolean(), nullable=False,
        server_default=sa.false()))
    op.add_column("companies", sa.Column(
        "whatsapp_ai_superadmin_disabled", Boolean(),
        nullable=False, server_default=sa.false()))

    for name, col in (
        ("ai_enabled", sa.Column("ai_enabled", Boolean(),
                                 nullable=False,
                                 server_default=sa.false())),
        ("ai_mode", sa.Column("ai_mode", String(10),
                              nullable=False,
                              server_default="draft")),
        ("ai_instructions", sa.Column("ai_instructions", Text(),
                                      nullable=True)),
        ("ai_tone", sa.Column("ai_tone", String(200),
                              nullable=True)),
        ("ai_handoff_keywords", sa.Column("ai_handoff_keywords",
                                          Text(), nullable=True)),
        ("ai_handoff_on_final_price", sa.Column(
            "ai_handoff_on_final_price", Boolean(), nullable=False,
            server_default=sa.true())),
        ("ai_handoff_on_complaint", sa.Column(
            "ai_handoff_on_complaint", Boolean(), nullable=False,
            server_default=sa.true())),
        ("ai_escalate_angry", sa.Column(
            "ai_escalate_angry", Boolean(), nullable=False,
            server_default=sa.true())),
        ("ai_update_lead_stage", sa.Column(
            "ai_update_lead_stage", Boolean(), nullable=False,
            server_default=sa.true())),
        ("ai_respect_work_hours", sa.Column(
            "ai_respect_work_hours", Boolean(), nullable=False,
            server_default=sa.true())),
        ("ai_work_start", sa.Column("ai_work_start", String(5),
                                    nullable=True)),
        ("ai_work_end", sa.Column("ai_work_end", String(5),
                                  nullable=True)),
        ("ai_max_per_conversation", sa.Column(
            "ai_max_per_conversation", Integer(), nullable=False,
            server_default="20")),
        ("ai_max_per_day", sa.Column(
            "ai_max_per_day", Integer(), nullable=False,
            server_default="100")),
    ):
        op.add_column("whatsapp_integrations", col)

    for name, col in (
        ("ai_state", sa.Column("ai_state", String(12),
                               nullable=False, server_default="on")),
        ("ai_paused_reason", sa.Column("ai_paused_reason",
                                       String(200), nullable=True)),
        ("ai_language", sa.Column("ai_language", String(8),
                                  nullable=True)),
        ("ai_intent", sa.Column("ai_intent", String(40),
                                nullable=True)),
        ("ai_sentiment", sa.Column("ai_sentiment", String(16),
                                   nullable=True)),
        ("ai_next_step", sa.Column("ai_next_step", String(500),
                                   nullable=True)),
        ("ai_reply_count", sa.Column("ai_reply_count", Integer(),
                                     nullable=False,
                                     server_default="0")),
        ("ai_last_at", sa.Column("ai_last_at", DateTime(),
                                 nullable=True)),
    ):
        op.add_column("whatsapp_conversations", col)
    op.create_index("ix_whatsapp_conversations_ai_state",
                    "whatsapp_conversations", ["ai_state"])

    for name, col in (
        ("ai_transcript", sa.Column("ai_transcript", Text(),
                                    nullable=True)),
        ("ai_image_summary", sa.Column("ai_image_summary", Text(),
                                       nullable=True)),
        ("ai_language", sa.Column("ai_language", String(8),
                                  nullable=True)),
        ("ai_translation", sa.Column("ai_translation", Text(),
                                     nullable=True)),
        ("ai_translation_lang", sa.Column("ai_translation_lang",
                                          String(8), nullable=True)),
    ):
        op.add_column("whatsapp_messages", col)

    op.create_table(
        "whatsapp_ai_knowledge",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("integration_id", Integer(),
                  _fk("whatsapp_integrations"), nullable=True),
        sa.Column("source_system", String(40), nullable=False,
                  server_default="marsoud"),
        sa.Column("title", String(200), nullable=False),
        sa.Column("body", Text(), nullable=False),
        sa.Column("is_enabled", Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    )
    for col in ("company_id", "integration_id", "source_system",
                "is_enabled"):
        op.create_index(f"ix_whatsapp_ai_knowledge_{col}",
                        "whatsapp_ai_knowledge", [col])

    op.create_table(
        "whatsapp_ai_drafts",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=False),
        sa.Column("integration_id", Integer(),
                  _fk("whatsapp_integrations"), nullable=True),
        sa.Column("inbound_message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=True),
        sa.Column("body", Text(), nullable=True),
        sa.Column("status", String(16), nullable=False,
                  server_default="draft"),
        sa.Column("mode", String(10), nullable=False,
                  server_default="draft"),
        sa.Column("language", String(8), nullable=True),
        sa.Column("intent", String(40), nullable=True),
        sa.Column("sentiment", String(16), nullable=True),
        sa.Column("next_step", String(500), nullable=True),
        sa.Column("handoff_reason", String(300), nullable=True),
        sa.Column("provider", String(20), nullable=True),
        sa.Column("model", String(80), nullable=True),
        sa.Column("input_tokens", Integer(), nullable=False,
                  server_default="0"),
        sa.Column("output_tokens", Integer(), nullable=False,
                  server_default="0"),
        sa.Column("total_tokens", Integer(), nullable=False,
                  server_default="0"),
        sa.Column("sent_message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=True),
        sa.Column("decided_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("decided_at", DateTime(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.UniqueConstraint("company_id", "inbound_message_id",
                            name="uq_wa_ai_draft_company_inbound"),
    )
    for col in ("company_id", "conversation_id", "integration_id",
                "inbound_message_id", "status", "created_at"):
        op.create_index(f"ix_whatsapp_ai_drafts_{col}",
                        "whatsapp_ai_drafts", [col])

    # Plan backfill: AI subitem wherever automation already shows.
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
        if "whatsapp_automation.automation" in items and \
                "whatsapp_ai.ai_settings" not in items:
            items.append("whatsapp_ai.ai_settings")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    op.drop_table("whatsapp_ai_drafts")
    op.drop_table("whatsapp_ai_knowledge")
    for col in ("ai_translation_lang", "ai_translation",
                "ai_language", "ai_image_summary", "ai_transcript"):
        op.drop_column("whatsapp_messages", col)
    op.drop_index("ix_whatsapp_conversations_ai_state",
                  table_name="whatsapp_conversations")
    for col in ("ai_last_at", "ai_reply_count", "ai_next_step",
                "ai_sentiment", "ai_intent", "ai_language",
                "ai_paused_reason", "ai_state"):
        op.drop_column("whatsapp_conversations", col)
    for col in ("ai_max_per_day", "ai_max_per_conversation",
                "ai_work_end", "ai_work_start",
                "ai_respect_work_hours", "ai_update_lead_stage",
                "ai_escalate_angry", "ai_handoff_on_complaint",
                "ai_handoff_on_final_price", "ai_handoff_keywords",
                "ai_tone", "ai_instructions", "ai_mode",
                "ai_enabled"):
        op.drop_column("whatsapp_integrations", col)
    for col in ("whatsapp_ai_superadmin_disabled",
                "whatsapp_ai_enabled"):
        op.drop_column("companies", col)
