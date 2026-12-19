"""MARSOUD-PERF-QUEUE-01 / WEBP-01 / P95-01 (Abdelhamid 2026-12-19).

Batches 2-4 of the 31-point performance checklist:
- background_jobs: DB job queue (pending/running/done/failed,
  attempts + backoff, atomic claim, dedupe key).
- request_metrics: P50/P95/P99 response-time samples (generalised
  route only, no IDs/user data), bounded retention.
- companies.background_queue_enabled /
  background_queue_superadmin_disabled / webp_enabled switches.

Idempotent: every create checks existence first (create_all in
audits / partial re-runs are no-ops), same pattern as p147.
"""
from alembic import op
import sqlalchemy as sa

revision = "p148_perf_queue_webp_p95"
down_revision = "p147_realtime_change_feed"
branch_labels = None
depends_on = None

_COMPANY_COLS = [
    ("background_queue_enabled", sa.Boolean(), "true"),
    ("background_queue_superadmin_disabled", sa.Boolean(), "false"),
    ("webp_enabled", sa.Boolean(), "true"),
]


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table):
    return {c["name"] for c in
            sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    tables = _tables()
    if "background_jobs" not in tables:
        op.create_table(
            "background_jobs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("company_id", sa.Integer(),
                      sa.ForeignKey("companies.id"), nullable=True),
            sa.Column("kind", sa.String(60), nullable=False),
            sa.Column("title_ar", sa.String(200), nullable=False,
                      server_default=""),
            sa.Column("status", sa.String(20), nullable=False,
                      server_default="pending"),
            sa.Column("payload_json", sa.Text(), nullable=False,
                      server_default="{}"),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.Column("dedupe_key", sa.String(200), nullable=True,
                      unique=True),
            sa.Column("attempts", sa.Integer(), nullable=False,
                      server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False,
                      server_default="5"),
            sa.Column("run_after", sa.DateTime(), nullable=False),
            sa.Column("locked_at", sa.DateTime(), nullable=True),
            sa.Column("locked_by", sa.String(80), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_by_id", sa.Integer(),
                      sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=True),
            sa.Column("finished_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_bg_jobs_status_run_after", "background_jobs",
                        ["status", "run_after"])
        op.create_index("ix_bg_jobs_company_status", "background_jobs",
                        ["company_id", "status"])
        op.create_index("ix_bg_jobs_company_created", "background_jobs",
                        ["company_id", "created_at"])
        op.create_index("ix_background_jobs_company_id",
                        "background_jobs", ["company_id"])
        op.create_index("ix_background_jobs_kind",
                        "background_jobs", ["kind"])
        op.create_index("ix_background_jobs_status",
                        "background_jobs", ["status"])
        op.create_index("ix_background_jobs_created_at",
                        "background_jobs", ["created_at"])
    if "request_metrics" not in tables:
        op.create_table(
            "request_metrics",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("method", sa.String(10), nullable=False),
            sa.Column("route", sa.String(200), nullable=False),
            sa.Column("status_code", sa.Integer(), nullable=False),
            sa.Column("duration_ms", sa.Float(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=True),
        )
        op.create_index("ix_req_metrics_created", "request_metrics",
                        ["created_at"])
        op.create_index("ix_req_metrics_route_created",
                        "request_metrics", ["route", "created_at"])
        op.create_index("ix_request_metrics_company_id",
                        "request_metrics", ["company_id"])
    cols = _columns("companies")
    for name, type_, default in _COMPANY_COLS:
        if name not in cols:
            op.add_column("companies", sa.Column(
                name, type_, nullable=False, server_default=default))


def downgrade():
    tables = _tables()
    if "request_metrics" in tables:
        op.drop_table("request_metrics")
    if "background_jobs" in tables:
        op.drop_table("background_jobs")
    cols = _columns("companies")
    for name, _type, _default in _COMPANY_COLS:
        if name in cols:
            op.drop_column("companies", name)
