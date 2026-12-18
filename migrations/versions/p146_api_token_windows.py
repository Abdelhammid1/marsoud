"""MARSOUD-MOBILE-LOGIN-500-01 (Abdelhamid 2026-12-18).

Production reached p145 without api_token_windows: the original
migration h2c5e8a1b4d7 lives on an orphan branch that the p-chain
never passes through, so every authenticated /api/v1/* call read a
missing table in the rate limiter and returned 500 right after
mobile login. Create the table on the live chain, idempotently.
"""
from alembic import op
import sqlalchemy as sa

revision = "p146_api_token_windows"
down_revision = "p145_mobile_offline_actions"
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())
    if "api_token_windows" not in insp.get_table_names():
        op.create_table(
            "api_token_windows",
            sa.Column("token_id", sa.Integer(),
                      sa.ForeignKey("api_tokens.id", ondelete="CASCADE"),
                      primary_key=True),
            sa.Column("window_start_utc", sa.DateTime(),
                      primary_key=True),
            sa.Column("count", sa.Integer(),
                      nullable=False, server_default="0"),
        )


def downgrade():
    # Only drop when this chain created it; if the orphan-branch
    # migration also ran, the table predates p146. Dropping is
    # still safe (counters only), so keep it simple and symmetric
    # with h2c5e8a1b4d7.
    insp = sa.inspect(op.get_bind())
    if "api_token_windows" in insp.get_table_names():
        op.drop_table("api_token_windows")
