"""MARSOUD-CONTRACTS-UX-01 (Abdelhamid 2026-12-17) — contracts UX,
payment->invoice linking (multi-sprint), client portal tokens,
scheduled sprint tasks (tasks.start_date), internal-alert dedupe.

Revision ID: p128_contracts_ux
Revises: p127_contracts_module
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, Date, DateTime, Integer, String

revision = "p128_contracts_ux"
down_revision = "p127_contracts_module"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('tasks', sa.Column('start_date', Date()))
    op.create_index('ix_tasks_start_date', 'tasks', ['start_date'])
    op.add_column('companies', sa.Column(
        'contract_payment_terms_business_days', Integer(),
        nullable=False, server_default='5'))
    op.add_column('contracts', sa.Column(
        'payment_terms_business_days', Integer()))
    op.add_column('contracts', sa.Column(
        'invoice_mode', String(length=20), nullable=False,
        server_default='draft'))
    op.add_column('contract_payments', sa.Column(
        'invoiced_at', DateTime()))
    # New PaymentStatus values (Postgres native enum; SQLite stores
    # the name as text so nothing is needed there).
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        for value in ('PARTIALLY_PAID', 'OVERDUE'):
            op.execute(
                "ALTER TYPE paymentstatus ADD VALUE IF NOT EXISTS "
                f"'{value}'")
    op.create_table('contract_payment_sprints',
        sa.Column('payment_id', Integer(),
                  sa.ForeignKey('contract_payments.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('sprint_id', Integer(),
                  sa.ForeignKey('contract_sprints.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
        sa.UniqueConstraint('payment_id', 'sprint_id',
                            name='uq_contract_payment_sprint'))
    op.create_index('ix_contract_payment_sprints_payment_id',
                    'contract_payment_sprints', ['payment_id'])
    op.create_index('ix_contract_payment_sprints_sprint_id',
                    'contract_payment_sprints', ['sprint_id'])
    op.create_index('ix_contract_payment_sprints_company_id',
                    'contract_payment_sprints', ['company_id'])
    # Backfill join rows from the legacy single sprint_id.
    op.execute(
        "INSERT INTO contract_payment_sprints "
        "(payment_id, sprint_id, company_id, created_by_id, "
        " created_at, updated_at) "
        "SELECT id, sprint_id, company_id, created_by_id, "
        "created_at, updated_at FROM contract_payments "
        "WHERE sprint_id IS NOT NULL")
    op.create_table('contract_portal_tokens',
        sa.Column('contract_id', Integer(),
                  sa.ForeignKey('contracts.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('token_hash', String(length=64), nullable=False),
        sa.Column('label', String(length=120)),
        sa.Column('expires_at', DateTime()),
        sa.Column('revoked_at', DateTime()),
        sa.Column('last_used_at', DateTime()),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
        sa.UniqueConstraint('token_hash'))
    op.create_index('ix_contract_portal_tokens_contract_id',
                    'contract_portal_tokens', ['contract_id'])
    op.create_index('ix_contract_portal_tokens_token_hash',
                    'contract_portal_tokens', ['token_hash'])
    op.create_index('ix_contract_portal_tokens_company_id',
                    'contract_portal_tokens', ['company_id'])
    with op.batch_alter_table('contract_reminders_sent') as batch:
        batch.add_column(sa.Column(
            'payment_id', Integer(),
            sa.ForeignKey('contract_payments.id', ondelete='CASCADE', name='fk_contract_reminders_payment')))
        batch.add_column(sa.Column(
            'sprint_id', Integer(),
            sa.ForeignKey('contract_sprints.id', ondelete='CASCADE', name='fk_contract_reminders_sprint')))
        batch.add_column(sa.Column('dedupe_key', String(length=200)))
    op.create_index('ix_contract_reminders_sent_payment_id',
                    'contract_reminders_sent', ['payment_id'])
    op.create_index('ix_contract_reminders_sent_sprint_id',
                    'contract_reminders_sent', ['sprint_id'])
    op.create_index('ix_contract_reminders_sent_dedupe_key',
                    'contract_reminders_sent', ['dedupe_key'], unique=True)


def downgrade():
    op.drop_index('ix_contract_reminders_sent_dedupe_key',
                  table_name='contract_reminders_sent')
    op.drop_index('ix_contract_reminders_sent_sprint_id',
                  table_name='contract_reminders_sent')
    op.drop_index('ix_contract_reminders_sent_payment_id',
                  table_name='contract_reminders_sent')
    with op.batch_alter_table('contract_reminders_sent') as batch:
        batch.drop_column('dedupe_key')
        batch.drop_column('sprint_id')
        batch.drop_column('payment_id')
    op.drop_table('contract_portal_tokens')
    op.drop_table('contract_payment_sprints')
    op.drop_column('contract_payments', 'invoiced_at')
    op.drop_column('contracts', 'invoice_mode')
    op.drop_column('contracts', 'payment_terms_business_days')
    op.drop_column('companies', 'contract_payment_terms_business_days')
    op.drop_index('ix_tasks_start_date', table_name='tasks')
    op.drop_column('tasks', 'start_date')
