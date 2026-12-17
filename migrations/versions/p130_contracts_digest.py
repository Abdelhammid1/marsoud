"""MARSOUD-CONTRACTS-DIGEST-01 (Abdelhamid 2026-12-17) — internal
morning digest settings on companies + daily dedupe table.

Revision ID: p130_contracts_digest
Revises: p129_contracts_suite
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, Date, DateTime, Integer, String

revision = "p130_contracts_digest"
down_revision = "p129_contracts_suite"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'contract_digest_enabled', Boolean(), nullable=False,
            server_default=sa.false()))
        batch.add_column(sa.Column(
            'contract_digest_time', String(length=5), nullable=False,
            server_default='08:00'))
        batch.add_column(sa.Column(
            'contract_digest_weekdays', String(length=30)))
        batch.add_column(sa.Column(
            'contract_digest_roles', String(length=200), nullable=False,
            server_default='owner,admin,ceo,project_manager'))
        batch.add_column(sa.Column(
            'contract_digest_last_sent_on', Date()))
        batch.add_column(sa.Column(
            'contract_digest_last_status', String(length=30)))
    op.create_table(
        'contract_digest_sent',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
        sa.Column('digest_date', Date(), nullable=False),
        sa.Column('recipients_count', Integer(), nullable=False,
                  server_default='0'),
        sa.Column('status', String(length=30), nullable=False,
                  server_default='sent'),
        sa.Column('sent_at', DateTime(), nullable=False),
        sa.UniqueConstraint('company_id', 'digest_date',
                            name='uq_contract_digest_day'))
    op.create_index('ix_contract_digest_sent_company_id',
                    'contract_digest_sent', ['company_id'])
    op.create_index('ix_contract_digest_sent_digest_date',
                    'contract_digest_sent', ['digest_date'])


def downgrade():
    op.drop_index('ix_contract_digest_sent_digest_date',
                  table_name='contract_digest_sent')
    op.drop_index('ix_contract_digest_sent_company_id',
                  table_name='contract_digest_sent')
    op.drop_table('contract_digest_sent')
    with op.batch_alter_table('companies') as batch:
        batch.drop_column('contract_digest_last_status')
        batch.drop_column('contract_digest_last_sent_on')
        batch.drop_column('contract_digest_roles')
        batch.drop_column('contract_digest_weekdays')
        batch.drop_column('contract_digest_time')
        batch.drop_column('contract_digest_enabled')
