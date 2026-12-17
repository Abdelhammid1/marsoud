"""MARSOUD-AI-FAB-HIDE-01 (Abdelhamid 2026-12-17) — per-user
preference to hide the floating AI assistant («ابن الشركة») button:
users.ai_guide_fab_hidden. Server-side so hiding sticks across
refresh, navigation and devices; restored from the account menu
(«إظهار مساعد الذكاء الاصطناعي») or Alt+A.

Revision ID: p144_ai_fab_hidden
Revises: p143_whatsapp_starter
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean

revision = "p144_ai_fab_hidden"
down_revision = "p143_whatsapp_starter"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column(
        "ai_guide_fab_hidden", Boolean(), nullable=False,
        server_default=sa.false()))


def downgrade():
    op.drop_column("users", "ai_guide_fab_hidden")
