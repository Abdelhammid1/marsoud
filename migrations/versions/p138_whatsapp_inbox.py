"""MARSOUD-WHATSAPP-INBOX-01 (Abdelhamid 2026-12-17) — WhatsApp
batch 2: inbox + manual reply + templates.

- whatsapp_conversations: tags/department/source, first inbound +
  first response + SLA due/escalated, soft typing lock,
  welcome/out-of-hours sent markers.
- whatsapp_messages: template params, private media path/name/size.
- whatsapp_integrations: welcome + departments, out-of-hours +
  work hours, first-response SLA minutes, test mode + test phone.
- New: whatsapp_templates (Meta mirror: name/language/category/
  approval/components/variables), whatsapp_send_queue (retry +
  dead-letter), whatsapp_internal_notes, whatsapp_quick_replies.
- Plan backfill: whatsapp_inbox.index subitem wherever the batch-1
  settings subitem already shows (Growth/Pro; Starter untouched).

Revision ID: p138_whatsapp_inbox
Revises: p137_whatsapp_foundation
"""
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String, Text

revision = "p138_whatsapp_inbox"
down_revision = "p137_whatsapp_foundation"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("whatsapp_conversations") as batch:
        batch.add_column(sa.Column("tags_json", Text(), nullable=True))
        batch.add_column(sa.Column("department", String(80),
                                   nullable=True))
        batch.add_column(sa.Column("source_label", String(80),
                                   nullable=True))
        batch.add_column(sa.Column("first_inbound_at", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column("first_response_at", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column("sla_due_at", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column("sla_escalated_at", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column(
            "typing_user_id", Integer(),
            sa.ForeignKey("users.id", name="fk_wa_conv_typing_user"),
            nullable=True))
        batch.add_column(sa.Column("typing_until", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column(
            "lock_user_id", Integer(),
            sa.ForeignKey("users.id", name="fk_wa_conv_lock_user"),
            nullable=True))
        batch.add_column(sa.Column("lock_until", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column("welcome_sent_at", DateTime(),
                                   nullable=True))
        batch.add_column(sa.Column("ooo_sent_at", DateTime(),
                                   nullable=True))
    for col in ("department", "source_label", "sla_due_at"):
        op.create_index(f"ix_whatsapp_conversations_{col}",
                        "whatsapp_conversations", [col])

    with op.batch_alter_table("whatsapp_messages") as batch:
        batch.add_column(sa.Column("template_params_json", Text(),
                                   nullable=True))
        batch.add_column(sa.Column("media_path", String(300),
                                   nullable=True))
        batch.add_column(sa.Column("media_filename", String(200),
                                   nullable=True))
        batch.add_column(sa.Column("media_size", Integer(),
                                   nullable=True))

    with op.batch_alter_table("whatsapp_integrations") as batch:
        batch.add_column(sa.Column(
            "welcome_enabled", Boolean(), nullable=False,
            server_default=sa.false()))
        batch.add_column(sa.Column("welcome_text", Text(),
                                   nullable=True))
        batch.add_column(sa.Column("departments_json", Text(),
                                   nullable=True))
        batch.add_column(sa.Column(
            "ooo_enabled", Boolean(), nullable=False,
            server_default=sa.false()))
        batch.add_column(sa.Column("ooo_text", Text(),
                                   nullable=True))
        batch.add_column(sa.Column(
            "work_start", String(5), nullable=False,
            server_default="09:00"))
        batch.add_column(sa.Column(
            "work_end", String(5), nullable=False,
            server_default="18:00"))
        batch.add_column(sa.Column(
            "sla_first_response_minutes", Integer(), nullable=False,
            server_default="60"))
        batch.add_column(sa.Column(
            "test_mode", Boolean(), nullable=False,
            server_default=sa.false()))
        batch.add_column(sa.Column("test_phone", String(32),
                                   nullable=True))

    op.create_table(
        "whatsapp_templates",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("integration_id", Integer(),
                  sa.ForeignKey("whatsapp_integrations.id"),
                  nullable=True),
        sa.Column("meta_id", String(80), nullable=True),
        sa.Column("name", String(120), nullable=False),
        sa.Column("language", String(16), nullable=False,
                  server_default="ar"),
        sa.Column("category", String(24), nullable=False,
                  server_default="UTILITY"),
        sa.Column("status", String(24), nullable=False,
                  server_default="DRAFT"),
        sa.Column("components_json", Text(), nullable=True),
        sa.Column("variables_json", Text(), nullable=True),
        sa.Column("rejected_reason", String(500), nullable=True),
        sa.Column("source", String(20), nullable=False,
                  server_default="marsoud"),
        sa.Column("last_synced_at", DateTime(), nullable=True),
        sa.Column("created_by_id", Integer(),
                  sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    )
    op.create_index(
        "uq_wa_template_company_number_name_lang",
        "whatsapp_templates",
        ["company_id", "integration_id", "name", "language"],
        unique=True)
    for col in ("company_id", "integration_id", "name", "status"):
        op.create_index(f"ix_whatsapp_templates_{col}",
                        "whatsapp_templates", [col])

    op.create_table(
        "whatsapp_send_queue",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("conversation_id", Integer(),
                  sa.ForeignKey("whatsapp_conversations.id"),
                  nullable=True),
        sa.Column("message_id", Integer(),
                  sa.ForeignKey("whatsapp_messages.id"),
                  nullable=True),
        sa.Column("integration_id", Integer(),
                  sa.ForeignKey("whatsapp_integrations.id"),
                  nullable=True),
        sa.Column("payload_json", Text(), nullable=False),
        sa.Column("status", String(16), nullable=False,
                  server_default="queued"),
        sa.Column("attempts", Integer(), nullable=False,
                  server_default="0"),
        sa.Column("max_attempts", Integer(), nullable=False,
                  server_default="5"),
        sa.Column("next_attempt_at", DateTime(), nullable=True),
        sa.Column("last_error", Text(), nullable=True),
        sa.Column("error_code", String(40), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    )
    for col in ("company_id", "conversation_id", "message_id",
                "integration_id", "status", "next_attempt_at",
                "created_at"):
        op.create_index(f"ix_whatsapp_send_queue_{col}",
                        "whatsapp_send_queue", [col])

    op.create_table(
        "whatsapp_internal_notes",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("conversation_id", Integer(),
                  sa.ForeignKey("whatsapp_conversations.id"),
                  nullable=False),
        sa.Column("body", Text(), nullable=False),
        sa.Column("author_id", Integer(),
                  sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    )
    for col in ("company_id", "conversation_id", "created_at"):
        op.create_index(f"ix_whatsapp_internal_notes_{col}",
                        "whatsapp_internal_notes", [col])

    op.create_table(
        "whatsapp_quick_replies",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(),
                  sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("title", String(120), nullable=False),
        sa.Column("body", Text(), nullable=False),
        sa.Column("department", String(80), nullable=True),
        sa.Column("created_by_id", Integer(),
                  sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    )
    op.create_index("ix_whatsapp_quick_replies_company_id",
                    "whatsapp_quick_replies", ["company_id"])

    # Plan backfill: inbox subitem wherever batch-1 settings shows.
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
        if "settings_whatsapp.index" in items and \
                "whatsapp_inbox.index" not in items:
            items.append("whatsapp_inbox.index")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    for table in ("whatsapp_quick_replies",
                  "whatsapp_internal_notes",
                  "whatsapp_send_queue", "whatsapp_templates"):
        op.drop_table(table)
    with op.batch_alter_table("whatsapp_integrations") as batch:
        for col in ("test_phone", "test_mode",
                    "sla_first_response_minutes", "work_end",
                    "work_start", "ooo_text", "ooo_enabled",
                    "departments_json", "welcome_text",
                    "welcome_enabled"):
            batch.drop_column(col)
    with op.batch_alter_table("whatsapp_messages") as batch:
        for col in ("media_size", "media_filename", "media_path",
                    "template_params_json"):
            batch.drop_column(col)
    for col in ("department", "source_label", "sla_due_at"):
        op.drop_index(f"ix_whatsapp_conversations_{col}",
                      table_name="whatsapp_conversations")
    with op.batch_alter_table("whatsapp_conversations") as batch:
        for col in ("ooo_sent_at", "welcome_sent_at", "lock_until",
                    "lock_user_id", "typing_until",
                    "typing_user_id", "sla_escalated_at",
                    "sla_due_at", "first_response_at",
                    "first_inbound_at", "source_label",
                    "department", "tags_json"):
            batch.drop_column(col)
