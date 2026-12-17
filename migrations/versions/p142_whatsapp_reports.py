"""MARSOUD-WHATSAPP-REPORTS-01 (Abdelhamid 2026-12-17) — WhatsApp
batch 6 (final): reports + superadmin completion. (p141 was batch
5 external systems on this stacked branch, so this is p142.)

- companies: whatsapp_csat_enabled (post-close CSAT, OFF by
  default), whatsapp_broadcast_enabled (company master switch),
  whatsapp_broadcast_superadmin_disabled (platform kill switch).
- whatsapp_conversations: identity_profile_id (unified identity),
  sla_risk_notified_at (breach-risk warning dedup), closed_at
  (CSAT cycle key).
- New: whatsapp_csat_surveys, whatsapp_broadcasts +
  whatsapp_broadcast_recipients (opt-in segmented broadcast, A/B,
  auto-stop), whatsapp_catalog_orders (draft order → draft
  invoice), whatsapp_flows + whatsapp_flow_responses,
  whatsapp_identity_profiles + whatsapp_identity_links,
  whatsapp_data_requests (export/delete evidence),
  whatsapp_cost_rates (company-entered estimate rates).
- Plan backfill: whatsapp_reports.reports subitem wherever the
  batch-5 external subitem already shows (Growth/Pro).

Revision ID: p142_whatsapp_reports
Revises: p141_whatsapp_external
"""
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, Numeric, String, Text

revision = "p142_whatsapp_reports"
down_revision = "p141_whatsapp_external"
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
        "whatsapp_csat_enabled", Boolean(), nullable=False,
        server_default=sa.false()))
    op.add_column("companies", sa.Column(
        "whatsapp_broadcast_enabled", Boolean(), nullable=False,
        server_default=sa.true()))
    op.add_column("companies", sa.Column(
        "whatsapp_broadcast_superadmin_disabled", Boolean(),
        nullable=False, server_default=sa.false()))

    _table("whatsapp_identity_profiles", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("display_name", String(150), nullable=True),
        sa.Column("lead_id", Integer(), _fk("leads"), nullable=True),
        sa.Column("customer_id", Integer(), _fk("customers"),
                  nullable=True),
        sa.Column("merged_into_id", Integer(),
                  sa.ForeignKey("whatsapp_identity_profiles.id"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    ], indexes=("company_id", "lead_id", "customer_id",
                "merged_into_id"))

    _table("whatsapp_identity_links", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("profile_id", Integer(), sa.ForeignKey(
            "whatsapp_identity_profiles.id", ondelete="CASCADE"),
            nullable=False),
        sa.Column("kind", String(16), nullable=False),
        sa.Column("value", String(200), nullable=False),
        sa.Column("created_at", DateTime(), nullable=False),
    ], indexes=("company_id", "profile_id", "kind", "value"),
        uniques=(sa.UniqueConstraint(
            "company_id", "kind", "value",
            name="uq_wa_identity_company_kind_value"),))

    with op.batch_alter_table("whatsapp_conversations") as batch:
        batch.add_column(sa.Column(
            "identity_profile_id", Integer(),
            sa.ForeignKey("whatsapp_identity_profiles.id",
                          name="fk_wa_conv_identity_profile"),
            nullable=True))
        batch.add_column(sa.Column(
            "sla_risk_notified_at", DateTime(), nullable=True))
        batch.add_column(sa.Column(
            "closed_at", DateTime(), nullable=True))
    op.create_index("ix_whatsapp_conversations_identity_profile_id",
                    "whatsapp_conversations",
                    ["identity_profile_id"])

    _table("whatsapp_csat_surveys", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=False),
        sa.Column("closed_key", String(40), nullable=False),
        sa.Column("assigned_to_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("department", String(80), nullable=True),
        sa.Column("status", String(16), nullable=False,
                  server_default="sent"),
        sa.Column("score", Integer(), nullable=True),
        sa.Column("comment", Text(), nullable=True),
        sa.Column("message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=True),
        sa.Column("sent_at", DateTime(), nullable=False),
        sa.Column("answered_at", DateTime(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    ], indexes=("company_id", "conversation_id", "assigned_to_id",
                "department", "status", "created_at"),
        uniques=(sa.UniqueConstraint(
            "company_id", "conversation_id", "closed_key",
            name="uq_wa_csat_company_conv_close"),))

    _table("whatsapp_broadcasts", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("integration_id", Integer(),
                  _fk("whatsapp_integrations"), nullable=True),
        sa.Column("name", String(150), nullable=False),
        sa.Column("template_a_id", Integer(),
                  _fk("whatsapp_templates"), nullable=False),
        sa.Column("template_b_id", Integer(),
                  _fk("whatsapp_templates"), nullable=True),
        sa.Column("params_json", Text(), nullable=True),
        sa.Column("segment_tag", String(40), nullable=True),
        sa.Column("segment_department", String(80), nullable=True),
        sa.Column("segment_source", String(80), nullable=True),
        sa.Column("status", String(16), nullable=False,
                  server_default="draft"),
        sa.Column("batch_size", Integer(), nullable=False,
                  server_default="20"),
        sa.Column("daily_cap", Integer(), nullable=False,
                  server_default="100"),
        sa.Column("stop_rate_pct", Integer(), nullable=False,
                  server_default="5"),
        sa.Column("stop_reason", String(300), nullable=True),
        sa.Column("reason", String(500), nullable=True),
        sa.Column("confirmed_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("confirmed_at", DateTime(), nullable=True),
        sa.Column("started_at", DateTime(), nullable=True),
        sa.Column("finished_at", DateTime(), nullable=True),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    ], indexes=("company_id", "integration_id", "template_a_id",
                "template_b_id", "status", "created_at"))

    _table("whatsapp_broadcast_recipients", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("broadcast_id", Integer(), sa.ForeignKey(
            "whatsapp_broadcasts.id", ondelete="CASCADE"),
            nullable=False),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=True),
        sa.Column("wa_id", String(32), nullable=False),
        sa.Column("variant", String(1), nullable=False,
                  server_default="A"),
        sa.Column("status", String(16), nullable=False,
                  server_default="pending"),
        sa.Column("message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=True),
        sa.Column("error_message", Text(), nullable=True),
        sa.Column("sent_at", DateTime(), nullable=True),
        sa.Column("reacted_at", DateTime(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    ], indexes=("company_id", "broadcast_id", "conversation_id",
                "wa_id", "status"),
        uniques=(sa.UniqueConstraint(
            "broadcast_id", "wa_id",
            name="uq_wa_broadcast_recipient"),))

    _table("whatsapp_catalog_orders", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=False),
        sa.Column("lead_id", Integer(), _fk("leads"), nullable=True),
        sa.Column("customer_id", Integer(), _fk("customers"),
                  nullable=True),
        sa.Column("status", String(16), nullable=False,
                  server_default="draft"),
        sa.Column("items_json", Text(), nullable=False,
                  server_default="[]"),
        sa.Column("total", Numeric(15, 2), nullable=False,
                  server_default="0"),
        sa.Column("currency", String(8), nullable=False,
                  server_default="SAR"),
        sa.Column("source", String(20), nullable=False,
                  server_default="staff"),
        sa.Column("invoice_id", Integer(), _fk("invoices"),
                  nullable=True),
        sa.Column("note", String(500), nullable=True),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("converted_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("converted_at", DateTime(), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    ], indexes=("company_id", "conversation_id", "lead_id",
                "customer_id", "status", "invoice_id",
                "created_at"))

    _table("whatsapp_flows", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("integration_id", Integer(),
                  _fk("whatsapp_integrations"), nullable=True),
        sa.Column("name", String(150), nullable=False),
        sa.Column("kind", String(16), nullable=False,
                  server_default="booking"),
        sa.Column("meta_flow_id", String(80), nullable=True),
        sa.Column("status", String(16), nullable=False,
                  server_default="draft"),
        sa.Column("definition_json", Text(), nullable=True),
        sa.Column("created_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    ], indexes=("company_id", "integration_id", "kind", "status"))

    _table("whatsapp_flow_responses", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("flow_id", Integer(), _fk("whatsapp_flows"),
                  nullable=True),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=False),
        sa.Column("message_id", Integer(),
                  _fk("whatsapp_messages"), nullable=True),
        sa.Column("data_json", Text(), nullable=True),
        sa.Column("order_id", Integer(),
                  _fk("whatsapp_catalog_orders"), nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
    ], indexes=("company_id", "flow_id", "conversation_id",
                "message_id", "created_at"),
        uniques=(sa.UniqueConstraint(
            "company_id", "message_id",
            name="uq_wa_flow_response_message"),))

    _table("whatsapp_data_requests", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("conversation_id", Integer(),
                  _fk("whatsapp_conversations"), nullable=True),
        sa.Column("wa_id_snapshot", String(32), nullable=True),
        sa.Column("kind", String(16), nullable=False),
        sa.Column("reason", String(500), nullable=False),
        sa.Column("status", String(16), nullable=False,
                  server_default="done"),
        sa.Column("summary_json", Text(), nullable=True),
        sa.Column("requested_by_id", Integer(), _fk("users"),
                  nullable=True),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("completed_at", DateTime(), nullable=True),
    ], indexes=("company_id", "conversation_id", "kind",
                "created_at"))

    _table("whatsapp_cost_rates", [
        sa.Column("id", Integer(), primary_key=True),
        sa.Column("company_id", Integer(), _fk("companies"),
                  nullable=False),
        sa.Column("category", String(24), nullable=False,
                  server_default="UTILITY"),
        sa.Column("template_name", String(120), nullable=True),
        sa.Column("external_system_id", Integer(),
                  _fk("whatsapp_external_systems"), nullable=True),
        sa.Column("rate", Numeric(12, 4), nullable=False,
                  server_default="0"),
        sa.Column("currency", String(8), nullable=False,
                  server_default="SAR"),
        sa.Column("created_at", DateTime(), nullable=False),
        sa.Column("updated_at", DateTime(), nullable=False),
    ], indexes=("company_id", "category", "template_name",
                "external_system_id"))

    # Plan backfill: reports subitem wherever external already shows.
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
        if "whatsapp_external.external_settings" in items and \
                "whatsapp_reports.reports" not in items:
            items.append("whatsapp_reports.reports")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    for table in ("whatsapp_cost_rates", "whatsapp_data_requests",
                  "whatsapp_flow_responses", "whatsapp_flows",
                  "whatsapp_catalog_orders",
                  "whatsapp_broadcast_recipients",
                  "whatsapp_broadcasts", "whatsapp_csat_surveys"):
        op.drop_table(table)
    op.drop_index("ix_whatsapp_conversations_identity_profile_id",
                  table_name="whatsapp_conversations")
    with op.batch_alter_table("whatsapp_conversations") as batch:
        batch.drop_column("closed_at")
        batch.drop_column("sla_risk_notified_at")
        batch.drop_column("identity_profile_id")
    op.drop_table("whatsapp_identity_links")
    op.drop_table("whatsapp_identity_profiles")
    for col in ("whatsapp_broadcast_superadmin_disabled",
                "whatsapp_broadcast_enabled",
                "whatsapp_csat_enabled"):
        op.drop_column("companies", col)
