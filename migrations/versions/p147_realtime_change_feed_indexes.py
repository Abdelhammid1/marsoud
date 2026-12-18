"""MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18).

Company change feed (mobile realtime polling) + composite indexes for
the hot mobile list queries audited in the realtime/speed plan:

- company_change_log table + companies.change_feed_enabled /
  change_feed_superadmin_disabled switches.
- tasks(company_id, assigned_to_id, status, deadline) — my-day /
  my-tasks; tasks(company_id, project_id, status).
- leads(company_id, assigned_to_id, status, next_meeting) — follow-ups.
- invoices(company_id, status, due_date), invoices(company_id,
  customer_id), invoices(company_id, issue_date) — list/filters/reports.
- notifications(user_id, company_id, read_at, created_at) — badge/list.
- whatsapp_conversations(company_id, assigned_to_id, last_message_at),
  whatsapp_messages(company_id, conversation_id, id) — inbox/detail.
- contracts(company_id, status, created_at).

Idempotent: every create checks existence first, so re-running on a
DB that already has a piece (create_all in audits) is a no-op.
"""
from alembic import op
import sqlalchemy as sa

revision = "p147_realtime_change_feed"
down_revision = "p146_api_token_windows"
branch_labels = None
depends_on = None

_INDEXES = [
    ("ix_tasks_company_assignee_status_deadline", "tasks",
     ["company_id", "assigned_to_id", "status", "deadline"]),
    ("ix_tasks_company_project_status", "tasks",
     ["company_id", "project_id", "status"]),
    ("ix_leads_company_assignee_status_meeting", "leads",
     ["company_id", "assigned_to_id", "status", "next_meeting"]),
    ("ix_invoices_company_status_due", "invoices",
     ["company_id", "status", "due_date"]),
    ("ix_invoices_company_customer", "invoices",
     ["company_id", "customer_id"]),
    ("ix_invoices_company_issue_date", "invoices",
     ["company_id", "issue_date"]),
    ("ix_notifications_user_company_read_created", "notifications",
     ["user_id", "company_id", "read_at", "created_at"]),
    ("ix_wa_conv_company_assignee_lastmsg", "whatsapp_conversations",
     ["company_id", "assigned_to_id", "last_message_at"]),
    ("ix_wa_msg_company_conv_id", "whatsapp_messages",
     ["company_id", "conversation_id", "id"]),
    ("ix_contracts_company_status_created", "contracts",
     ["company_id", "status", "created_at"]),
]


def _columns(insp, table):
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _index_names(insp, table):
    if table not in insp.get_table_names():
        return set()
    return {i["name"] for i in insp.get_indexes(table)}


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "company_change_log" not in insp.get_table_names():
        op.create_table(
            "company_change_log",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("company_id", sa.Integer(),
                      sa.ForeignKey("companies.id"),
                      nullable=False),
            sa.Column("surface", sa.String(40), nullable=False),
            sa.Column("entity_type", sa.String(60), nullable=False),
            sa.Column("entity_id", sa.Integer(), nullable=True),
            sa.Column("action", sa.String(20), nullable=False,
                      server_default="updated"),
            sa.Column("actor_id", sa.Integer(),
                      sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_change_log_company_id_id",
                        "company_change_log", ["company_id", "id"])
        op.create_index("ix_change_log_company_surface_id",
                        "company_change_log",
                        ["company_id", "surface", "id"])
        op.create_index("ix_company_change_log_company_id",
                        "company_change_log", ["company_id"])
        op.create_index("ix_company_change_log_surface",
                        "company_change_log", ["surface"])
        op.create_index("ix_company_change_log_created_at",
                        "company_change_log", ["created_at"])
    cols = _columns(insp, "companies")
    with op.batch_alter_table("companies") as batch:
        if "change_feed_enabled" not in cols:
            batch.add_column(sa.Column(
                "change_feed_enabled", sa.Boolean(),
                nullable=False, server_default=sa.true()))
        if "change_feed_superadmin_disabled" not in cols:
            batch.add_column(sa.Column(
                "change_feed_superadmin_disabled", sa.Boolean(),
                nullable=False, server_default=sa.false()))
    insp = sa.inspect(bind)
    for name, table, columns in _INDEXES:
        if table not in insp.get_table_names():
            continue
        if not set(columns) <= _columns(insp, table):
            continue
        if name in _index_names(insp, table):
            continue
        op.create_index(name, table, columns)


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for name, table, _columns_ in _INDEXES:
        if name in _index_names(insp, table):
            op.drop_index(name, table_name=table)
    cols = _columns(insp, "companies")
    with op.batch_alter_table("companies") as batch:
        if "change_feed_superadmin_disabled" in cols:
            batch.drop_column("change_feed_superadmin_disabled")
        if "change_feed_enabled" in cols:
            batch.drop_column("change_feed_enabled")
    if "company_change_log" in insp.get_table_names():
        op.drop_table("company_change_log")
