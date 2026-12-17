"""MARSOUD-WHATSAPP-STARTER-01 (Abdelhamid 2026-12-17) — WhatsApp
starter pack («الأساسيات الجاهزة»): one button seeds draft
templates / quick replies / disabled example rules / welcome
routing / starter knowledge / suggested tags per company, without
sending anything or submitting templates to Meta.

- companies: whatsapp_starter_seeded_at,
  whatsapp_starter_superadmin_disabled (platform kill switch for
  seeding), whatsapp_suggested_tags_json.
- whatsapp_templates: title_ar + usage_ar (human title and
  «متى تستخدمه» instead of the raw Meta name).
- whatsapp_quick_replies / whatsapp_automation_rules /
  whatsapp_ai_knowledge: source (marsoud / starter).

Revision ID: p143_whatsapp_starter
Revises: p142_whatsapp_reports
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, String, Text

revision = "p143_whatsapp_starter"
down_revision = "p142_whatsapp_reports"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("companies", sa.Column(
        "whatsapp_starter_seeded_at", DateTime(), nullable=True))
    op.add_column("companies", sa.Column(
        "whatsapp_starter_superadmin_disabled", Boolean(),
        nullable=False, server_default=sa.false()))
    op.add_column("companies", sa.Column(
        "whatsapp_suggested_tags_json", Text(), nullable=True))
    op.add_column("whatsapp_templates", sa.Column(
        "title_ar", String(120), nullable=True))
    op.add_column("whatsapp_templates", sa.Column(
        "usage_ar", Text(), nullable=True))
    for table in ("whatsapp_quick_replies",
                  "whatsapp_automation_rules",
                  "whatsapp_ai_knowledge"):
        op.add_column(table, sa.Column(
            "source", String(20), nullable=False,
            server_default="marsoud"))


def downgrade():
    for table in ("whatsapp_ai_knowledge",
                  "whatsapp_automation_rules",
                  "whatsapp_quick_replies"):
        op.drop_column(table, "source")
    op.drop_column("whatsapp_templates", "usage_ar")
    op.drop_column("whatsapp_templates", "title_ar")
    op.drop_column("companies", "whatsapp_suggested_tags_json")
    op.drop_column("companies",
                   "whatsapp_starter_superadmin_disabled")
    op.drop_column("companies", "whatsapp_starter_seeded_at")
