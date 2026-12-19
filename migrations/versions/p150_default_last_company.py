"""MARSOUD-DEFAULT-LAST-COMPANY-01 (Abdelhamid 2026-12-19).

users.default_company_id + users.last_company_id — per-user
«شركة افتراضية» and last-opened company, synced web + mobile.
Entry order: last → default → first (see
app/services/company_preference.py).

Idempotent both ways (existence checks), same pattern as p149,
so audits/partial re-runs are no-ops and downgrade is safe.
FK ON DELETE SET NULL: deleting a company never blocks on, or
dangles from, a user's preference. Batch mode so SQLite (dev /
audits) can add FK columns too; on PostgreSQL it is a plain
ALTER.
"""
from alembic import op
import sqlalchemy as sa

revision = "p150_default_last_company"
down_revision = "p149_push_complete"
branch_labels = None
depends_on = None


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table):
    return {c["name"] for c in
            sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    if "users" not in _tables():
        return
    cols = _columns("users")
    missing = [c for c in ("default_company_id", "last_company_id")
               if c not in cols]
    if not missing:
        return
    with op.batch_alter_table("users") as batch:
        for col in missing:
            batch.add_column(sa.Column(
                col, sa.Integer(),
                sa.ForeignKey(
                    "companies.id", ondelete="SET NULL",
                    name=f"fk_users_{col}"),
                nullable=True))


def downgrade():
    if "users" not in _tables():
        return
    cols = _columns("users")
    present = [c for c in ("last_company_id", "default_company_id")
               if c in cols]
    if not present:
        return
    with op.batch_alter_table("users") as batch:
        for col in present:
            batch.drop_column(col)
