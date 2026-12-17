"""MARSOUD-MOBILE-OFFLINE-01 (Abdelhamid 2026-12-17) — batch 6:
mobile offline action idempotency ledger
(mobile_offline_actions). One row per queued low-risk action
(task status / task comment / WhatsApp internal note) first
executed from the phone's offline queue; unique
(company_id, user_id, idempotency_key) makes retries return the
recorded result instead of re-executing.

Revision ID: p145_mobile_offline_actions
Revises: p144_ai_fab_hidden
"""
from alembic import op
import sqlalchemy as sa

revision = "p145_mobile_offline_actions"
down_revision = "p144_ai_fab_hidden"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mobile_offline_actions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(),
                  sa.ForeignKey("companies.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("idempotency_key", sa.String(80), nullable=False),
        sa.Column("action_type", sa.String(32), nullable=False),
        sa.Column("target_type", sa.String(32), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "company_id", "user_id", "idempotency_key",
            name="uq_mobile_offline_company_user_key"),
    )
    op.create_index("ix_mobile_offline_actions_company_id",
                    "mobile_offline_actions", ["company_id"])
    op.create_index("ix_mobile_offline_actions_user_id",
                    "mobile_offline_actions", ["user_id"])
    op.create_index("ix_mobile_offline_actions_created_at",
                    "mobile_offline_actions", ["created_at"])


def downgrade():
    op.drop_table("mobile_offline_actions")
