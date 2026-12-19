"""MARSOUD-PUSH-COMPLETE-01 (Abdelhamid 2026-12-19).

- notifications.dedup_key (+ index): central push/notification
  dedup.
- push_preferences: user/company push switches + categories.
- push_delivery_logs: send ledger for superadmin visibility.

Idempotent both ways (existence checks), same pattern as p148,
so audits/partial re-runs are no-ops and downgrade is safe.
"""
from alembic import op
import sqlalchemy as sa

revision = "p149_push_complete"
down_revision = "p148_perf_queue_webp_p95"
branch_labels = None
depends_on = None


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table):
    return {c["name"] for c in
            sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table):
    return {i["name"] for i in
            sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade():
    tables = _tables()
    if "notifications" in tables and \
            "dedup_key" not in _columns("notifications"):
        op.add_column("notifications",
                      sa.Column("dedup_key", sa.String(200),
                                nullable=True))
    if "notifications" in tables and \
            "ix_notifications_dedup_key" not in _indexes("notifications"):
        op.create_index("ix_notifications_dedup_key",
                        "notifications", ["dedup_key"])
    if "push_preferences" not in tables:
        op.create_table(
            "push_preferences",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(),
                      sa.ForeignKey("users.id", ondelete="CASCADE"),
                      nullable=True),
            sa.Column("company_id", sa.Integer(),
                      sa.ForeignKey("companies.id",
                                    ondelete="CASCADE"),
                      nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False,
                      server_default=sa.true()),
            sa.Column("categories_json", sa.Text(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("user_id", "company_id",
                                name="uq_push_pref_user_company"),
        )
        op.create_index("ix_push_preferences_user_id",
                        "push_preferences", ["user_id"])
        op.create_index("ix_push_preferences_company_id",
                        "push_preferences", ["company_id"])
    if "push_delivery_logs" not in tables:
        op.create_table(
            "push_delivery_logs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("notification_id", sa.Integer(),
                      sa.ForeignKey("notifications.id",
                                    ondelete="CASCADE"),
                      nullable=True),
            sa.Column("user_id", sa.Integer(),
                      sa.ForeignKey("users.id"), nullable=False),
            sa.Column("company_id", sa.Integer(),
                      sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("kind", sa.String(40), nullable=False,
                      server_default=""),
            sa.Column("category", sa.String(20), nullable=False,
                      server_default="system"),
            sa.Column("status", sa.String(30), nullable=False,
                      server_default="queued"),
            sa.Column("reason", sa.String(300), nullable=True),
            sa.Column("devices_total", sa.Integer(), nullable=False,
                      server_default="0"),
            sa.Column("devices_sent", sa.Integer(), nullable=False,
                      server_default="0"),
            sa.Column("devices_failed", sa.Integer(), nullable=False,
                      server_default="0"),
            sa.Column("attempts", sa.Integer(), nullable=False,
                      server_default="0"),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
        for col in ("notification_id", "user_id", "company_id",
                    "status", "created_at"):
            op.create_index(f"ix_push_delivery_logs_{col}",
                            "push_delivery_logs", [col])


def downgrade():
    tables = _tables()
    if "push_delivery_logs" in tables:
        op.drop_table("push_delivery_logs")
    if "push_preferences" in tables:
        op.drop_table("push_preferences")
    if "notifications" in tables:
        if "ix_notifications_dedup_key" in _indexes("notifications"):
            op.drop_index("ix_notifications_dedup_key",
                          table_name="notifications")
        if "dedup_key" in _columns("notifications"):
            op.drop_column("notifications", "dedup_key")
