"""MARSOUD-WHATSAPP-AUTOMATION-01 (Abdelhamid 2026-12-17) — WhatsApp
batch 3: scheduled follow-ups + event automation + button actions.
(p138 was batch 2 inbox on this stacked branch.)

- New: whatsapp_followups (scheduled approved-template sends,
  dedupe_key unique per company, cancel reason), whatsapp_
  automation_rules (event → condition → delay → template),
  whatsapp_automation_executions (ledger, deduped),
  whatsapp_button_actions (accept/reject/call/opt-out/transfer).
- companies: whatsapp_automation_enabled (company master switch),
  whatsapp_automation_superadmin_disabled (platform kill switch),
  whatsapp_auto_daily_limit, whatsapp_payment_link_url (company's
  existing gateway pattern), whatsapp_payment_template_id.
- Plan backfill: whatsapp_automation.automation subitem wherever
  the batch-2 inbox subitem already shows (Growth/Pro).

Revision ID: p139_whatsapp_automation
Revises: p138_whatsapp_inbox
"""
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String, Text

revision = "p139_whatsapp_automation"
down_revision = "p138_whatsapp_inbox"
branch_labels = None
depends_on = None


def _fk(table):
    return sa.ForeignKey(f"{table}.id")


def upgrade():
    op.add_column("companies", sa.Column(
            "whatsapp_automation_enabled", Boolean(),
            nullable=False, server_default=sa.true()))
    op.add_column("companies",sa.Column(
            "whatsapp_automation_superadmin_disabled", Boolean(),
            nullable=False, server_default=sa.false()))
    op.add_column("companies",sa.Column(
            "whatsapp_auto_daily_limit", Integer(), nullable=False,
            server_default="100"))
    op.add_column("companies",sa.Column(
            "whatsapp_payment_link_url", String(500), nullable=True))
    op.add_column("companies",sa.Column(
            "whatsapp_payment_template_id", Integer(), nullable=True))

    op.create_table(
        "whatsapp_automation_rules",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("name", String(150), nullable=False),
        sa.Column("event_type", String(40), nullable=False),
        sa.Column("template_id", Integer(),
                  _fk("whatsapp_templates"), nullable=False),
        sa.Column("integration_id", Integer(),
                  _fk("whatsapp_integrations"), nullable=True),
        sa.Column("delay_minutes", Integer(), nullable=False,
                  server_default="0"),
        sa.Column("condition_json", Text(), nullable=True),
        sa.Column("params_json", Text(), nullable=True),
        sa.Column("respect_work_hours", Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("is_enabled", Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("last_triggered_at", DateTime(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    )
    for col in ("company_id", "event_type", "template_id",
                "integration_id", "is_enabled"):
        op.create_index(f"ix_whatsapp_automation_rules_{col}",
                        "whatsapp_automation_rules", [col])

    op.create_table(
        "whatsapp_followups",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("integration_id", Integer(),
                  _fk("whatsapp_integrations"), nullable=True),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=True),
        sa.Column("lead_id", Integer(), _fk("leads"), nullable=True),
        sa.Column("customer_id", Integer(), _fk("customers"),
                  nullable=True),
        sa.Column("template_id", Integer(),
                  _fk("whatsapp_templates"), nullable=False),
        sa.Column("params_json", Text(), nullable=True),
        sa.Column("context_json", Text(), nullable=True),
        sa.Column("category", String(24), nullable=False,
                  server_default="UTILITY"),
        sa.Column("scheduled_at", DateTime(), nullable=False),
        sa.Column("status", String(16), nullable=False,
                  server_default="scheduled"),
        sa.Column("dedupe_key", String(200), nullable=False),
        sa.Column("source", String(30), nullable=False,
                  server_default="manual"),
        sa.Column("rule_id", Integer(),
                  _fk("whatsapp_automation_rules"), nullable=True),
        sa.Column("respect_work_hours", Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("cancel_reason", String(60), nullable=True),
        sa.Column("error_message", Text(), nullable=True),
        sa.Column("message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=True),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("sent_at", DateTime(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
        sa.UniqueConstraint("company_id", "dedupe_key",
                            name="uq_wa_followup_company_dedupe"),
    )
    for col in ("company_id", "integration_id", "conversation_id",
                "lead_id", "customer_id", "template_id",
                "scheduled_at", "status", "rule_id"):
        op.create_index(f"ix_whatsapp_followups_{col}",
                        "whatsapp_followups", [col])

    op.create_table(
        "whatsapp_automation_executions",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("rule_id", Integer(),
                  _fk("whatsapp_automation_rules"), nullable=True),
        sa.Column("event_type", String(40), nullable=False),
        sa.Column("dedupe_key", String(220), nullable=False),
        sa.Column("status", String(16), nullable=False,
                  server_default="scheduled"),
        sa.Column("followup_id", Integer(),
                  _fk("whatsapp_followups"), nullable=True),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=True),
        sa.Column("lead_id", Integer(), _fk("leads"), nullable=True),
        sa.Column("customer_id", Integer(), _fk("customers"),
                  nullable=True),
        sa.Column("context_json", Text(), nullable=True),
        sa.Column("detail", String(500), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("executed_at", DateTime(), nullable=True),
        sa.UniqueConstraint("company_id", "dedupe_key",
                            name="uq_wa_exec_company_dedupe"),
    )
    for col in ("company_id", "rule_id", "event_type", "status",
                "followup_id", "conversation_id", "lead_id",
                "customer_id", "created_at"):
        op.create_index(
            f"ix_whatsapp_automation_executions_{col}",
            "whatsapp_automation_executions", [col])

    op.create_table(
        "whatsapp_button_actions",
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=False),
        sa.Column("message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=False),
        sa.Column("lead_id", Integer(), _fk("leads"), nullable=True),
        sa.Column("customer_id", Integer(), _fk("customers"),
                  nullable=True),
        sa.Column("action", String(30), nullable=False),
        sa.Column("button_id", String(200), nullable=True),
        sa.Column("button_title", String(300), nullable=True),
        sa.Column("context_type", String(30), nullable=True),
        sa.Column("context_id", Integer(), nullable=True),
        sa.Column("status", String(16), nullable=False,
                  server_default="done"),
        sa.Column("detail", String(500), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.UniqueConstraint("company_id", "message_id",
                            name="uq_wa_button_company_message"),
    )
    for col in ("company_id", "conversation_id", "message_id",
                "lead_id", "customer_id", "action", "created_at"):
        op.create_index(f"ix_whatsapp_button_actions_{col}",
                        "whatsapp_button_actions", [col])

    # Plan backfill: automation subitem wherever inbox already shows.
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
        if "whatsapp_inbox.index" in items and \
                "whatsapp_automation.automation" not in items:
            items.append("whatsapp_automation.automation")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    for table in ("whatsapp_button_actions",
                  "whatsapp_automation_executions",
                  "whatsapp_followups",
                  "whatsapp_automation_rules"):
        op.drop_table(table)
    for col in ("whatsapp_payment_template_id",
                "whatsapp_payment_link_url",
                "whatsapp_auto_daily_limit",
                "whatsapp_automation_superadmin_disabled",
                "whatsapp_automation_enabled"):
        op.drop_column("companies", col)
