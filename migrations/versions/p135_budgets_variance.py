"""MARSOUD-BUDGETS-VARIANCE-01 (Abdelhamid 2026-12-17) — monthly
budgets per cost centre + variance reports (batch E, item 6).

- budgets / budget_lines / budget_events / budget_alert_logs
- companies.budget_alert_threshold_pct (default 90) +
  budgets_superadmin_disabled kill switch
- plan sub-item backfill for budgets.index (accounting module is in
  every PLAN_SEED plan; explicit allowed_subitems lists that already
  include the reports page get budgets too — same lesson as
  p132/p133/p134). NULL lists allow everything.

Revision ID: p135_budgets_variance
Revises: p134_cashflow_forecast
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import (
    Boolean, DateTime, Integer, Numeric, String, Text,
)

revision = "p135_budgets_variance"
down_revision = "p134_cashflow_forecast"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'budget_alert_threshold_pct', Integer(), nullable=False,
            server_default='90'))
        batch.add_column(sa.Column(
            'budgets_superadmin_disabled', Boolean(), nullable=False,
            server_default=sa.false()))
    op.create_table(
        'budgets',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('year', Integer(), nullable=False),
        sa.Column('month', Integer(), nullable=False),
        sa.Column('status', String(length=12), nullable=False),
        sa.Column('notes', Text(), nullable=True),
        sa.Column('created_by_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved_by_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved_at', DateTime(), nullable=True),
        sa.Column('approval_reason', Text(), nullable=True),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
        sa.UniqueConstraint('company_id', 'year', 'month',
                            name='uq_budget_company_period'),
    )
    op.create_index('ix_budgets_company_id', 'budgets', ['company_id'])
    op.create_index('ix_budgets_status', 'budgets', ['status'])
    op.create_table(
        'budget_lines',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('budget_id', Integer(),
                  sa.ForeignKey('budgets.id'), nullable=False),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('cost_center_id', Integer(),
                  sa.ForeignKey('cost_centers.id'), nullable=False),
        sa.Column('account_id', Integer(),
                  sa.ForeignKey('accounts.id'), nullable=True),
        sa.Column('line_type', String(length=10), nullable=False),
        sa.Column('planned_amount', Numeric(15, 2), nullable=False),
        sa.Column('note', Text(), nullable=True),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index('ix_budget_lines_budget_id', 'budget_lines',
                    ['budget_id'])
    op.create_index('ix_budget_lines_company_id', 'budget_lines',
                    ['company_id'])
    op.create_index('ix_budget_lines_cost_center_id', 'budget_lines',
                    ['cost_center_id'])
    op.create_index('ix_budget_lines_account_id', 'budget_lines',
                    ['account_id'])
    op.create_table(
        'budget_events',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('budget_id', Integer(),
                  sa.ForeignKey('budgets.id'), nullable=False),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('action', String(length=30), nullable=False),
        sa.Column('reason', Text(), nullable=True),
        sa.Column('actor_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', DateTime(), nullable=False),
    )
    op.create_index('ix_budget_events_budget_id', 'budget_events',
                    ['budget_id'])
    op.create_index('ix_budget_events_company_id', 'budget_events',
                    ['company_id'])
    op.create_table(
        'budget_alert_logs',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('budget_id', Integer(),
                  sa.ForeignKey('budgets.id'), nullable=False),
        sa.Column('cost_center_id', Integer(),
                  sa.ForeignKey('cost_centers.id'), nullable=False),
        sa.Column('account_key', String(length=20), nullable=False),
        sa.Column('line_type', String(length=10), nullable=False),
        sa.Column('threshold_pct', Integer(), nullable=False),
        sa.Column('consumption_pct', Numeric(10, 2), nullable=False),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.UniqueConstraint(
            'company_id', 'budget_id', 'cost_center_id', 'account_key',
            'line_type', 'threshold_pct', name='uq_budget_alert_dedup'),
    )
    op.create_index('ix_budget_alert_logs_company_id',
                    'budget_alert_logs', ['company_id'])
    op.create_index('ix_budget_alert_logs_budget_id',
                    'budget_alert_logs', ['budget_id'])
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
                and "budgets.index" not in items):
            items.append("budgets.index")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    op.drop_index('ix_budget_alert_logs_budget_id',
                  table_name='budget_alert_logs')
    op.drop_index('ix_budget_alert_logs_company_id',
                  table_name='budget_alert_logs')
    op.drop_table('budget_alert_logs')
    op.drop_index('ix_budget_events_company_id',
                  table_name='budget_events')
    op.drop_index('ix_budget_events_budget_id',
                  table_name='budget_events')
    op.drop_table('budget_events')
    op.drop_index('ix_budget_lines_account_id',
                  table_name='budget_lines')
    op.drop_index('ix_budget_lines_cost_center_id',
                  table_name='budget_lines')
    op.drop_index('ix_budget_lines_company_id',
                  table_name='budget_lines')
    op.drop_index('ix_budget_lines_budget_id',
                  table_name='budget_lines')
    op.drop_table('budget_lines')
    op.drop_index('ix_budgets_status', table_name='budgets')
    op.drop_index('ix_budgets_company_id', table_name='budgets')
    op.drop_table('budgets')
    with op.batch_alter_table('companies') as batch:
        batch.drop_column('budgets_superadmin_disabled')
        batch.drop_column('budget_alert_threshold_pct')
