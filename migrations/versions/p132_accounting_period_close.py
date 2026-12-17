"""MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 (Abdelhamid 2026-12-17) —
accounting period close: per-company lock date (NULL = never locked,
zero behaviour change) + immutable close/reopen audit log with a
trial-balance snapshot on close.

Revision ID: p132_accounting_period_close
Revises: p131_invoice_recognition
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Date, DateTime, Integer, String, Text

revision = "p132_accounting_period_close"
down_revision = "p131_invoice_recognition"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'accounting_locked_through', Date(), nullable=True))
    op.create_table(
        'accounting_period_lock_logs',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('action', String(length=24), nullable=False),
        sa.Column('locked_through_before', Date(), nullable=True),
        sa.Column('locked_through_after', Date(), nullable=True),
        sa.Column('reason', Text(), nullable=False),
        sa.Column('snapshot_json', Text(), nullable=True),
        sa.Column('actor_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', DateTime(), nullable=False),
    )
    op.create_index('ix_accounting_period_lock_logs_company_id',
                    'accounting_period_lock_logs', ['company_id'])
    op.create_index('ix_accounting_period_lock_logs_action',
                    'accounting_period_lock_logs', ['action'])
    op.create_index('ix_accounting_period_lock_logs_created_at',
                    'accounting_period_lock_logs', ['created_at'])
    # New sub-item: plans with an explicit allowed_subitems list that
    # already include the journals page get the period-close page too,
    # or it would 403 for every existing tenant until re-ticked
    # (same lesson as MARSOUD-PLAN-SUBITEMS-27). NULL lists already
    # allow everything and stay untouched.
    import json
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT id, allowed_subitems FROM plans "
        "WHERE allowed_subitems IS NOT NULL")).fetchall()
    for plan_id, raw in rows:
        try:
            items = json.loads(raw or "[]")
        except (ValueError, TypeError):
            continue
        if ("journals.index" in items
                and "accounting_period.index" not in items):
            items.append("accounting_period.index")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    op.drop_index('ix_accounting_period_lock_logs_created_at',
                  table_name='accounting_period_lock_logs')
    op.drop_index('ix_accounting_period_lock_logs_action',
                  table_name='accounting_period_lock_logs')
    op.drop_index('ix_accounting_period_lock_logs_company_id',
                  table_name='accounting_period_lock_logs')
    op.drop_table('accounting_period_lock_logs')
    with op.batch_alter_table('companies') as batch:
        batch.drop_column('accounting_locked_through')
