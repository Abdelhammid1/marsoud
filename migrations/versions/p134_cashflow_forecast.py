"""MARSOUD-CASHFLOW-FORECAST-01 (Abdelhamid 2026-12-17) — company-wide
13-week cash-flow forecast (batch D, item 5).

- companies.payroll_payday_day (default 28, clamped to month end)
- companies.cashflow_forecast_enabled + superadmin kill switch
- cashflow_manual_items (one-off expected in/out, no journal)
- plan sub-item backfill for reports.cashflow_forecast

Revision ID: p134_cashflow_forecast
Revises: p133_leads_automation
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, Text

revision = "p134_cashflow_forecast"
down_revision = "p133_leads_automation"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'payroll_payday_day', Integer(), nullable=False,
            server_default='28'))
        batch.add_column(sa.Column(
            'cashflow_forecast_enabled', Boolean(), nullable=False,
            server_default=sa.true()))
        batch.add_column(sa.Column(
            'cashflow_forecast_superadmin_disabled', Boolean(),
            nullable=False, server_default=sa.false()))
    op.create_table(
        'cashflow_manual_items',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('title', String(length=200), nullable=False),
        sa.Column('direction', String(length=3), nullable=False),
        sa.Column('amount', Numeric(15, 2), nullable=False),
        sa.Column('currency', String(length=3), nullable=False),
        sa.Column('due_date', Date(), nullable=False),
        sa.Column('note', Text(), nullable=True),
        sa.Column('created_by_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', DateTime(), nullable=False),
    )
    op.create_index('ix_cashflow_manual_items_company_id',
                    'cashflow_manual_items', ['company_id'])
    op.create_index('ix_cashflow_manual_items_due_date',
                    'cashflow_manual_items', ['due_date'])
    # New sub-item: plans with an explicit allowed_subitems list that
    # already include the reports page get the forecast too (same
    # lesson as p132/p133). NULL lists allow everything.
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
        if ("reports.index" in items
                and "reports.cashflow_forecast" not in items):
            items.append("reports.cashflow_forecast")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    op.drop_index('ix_cashflow_manual_items_due_date',
                  table_name='cashflow_manual_items')
    op.drop_index('ix_cashflow_manual_items_company_id',
                  table_name='cashflow_manual_items')
    op.drop_table('cashflow_manual_items')
    with op.batch_alter_table('companies') as batch:
        for col in ('cashflow_forecast_superadmin_disabled',
                    'cashflow_forecast_enabled', 'payroll_payday_day'):
            batch.drop_column(col)
