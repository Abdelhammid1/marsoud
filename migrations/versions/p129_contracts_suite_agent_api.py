"""MARSOUD-CONTRACTS-SUITE-01 + MARSOUD-AGENT-API-01 (Abdelhamid
2026-12-17) — contract templates, acceptance minutes, safe email test
mode, company-scoped agent API keys + audit log.

Revision ID: p129_contracts_suite
Revises: p128_contracts_ux
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String, Text

revision = "p129_contracts_suite"
down_revision = "p128_contracts_ux"
branch_labels = None
depends_on = None


def _base_cols():
    return [
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    ]


def upgrade():
    # batch mode: SQLite cannot ALTER-add FK columns directly.
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'contract_email_test_mode', Boolean(), nullable=False,
            server_default=sa.false()))
        batch.add_column(sa.Column(
            'agent_api_enabled', Boolean(), nullable=False,
            server_default=sa.true()))
    with op.batch_alter_table('api_tokens') as batch:
        batch.add_column(sa.Column(
            'company_id', Integer(), sa.ForeignKey('companies.id', name='fk_api_tokens_company_id')))
        batch.add_column(sa.Column('expires_at', DateTime()))
        batch.add_column(sa.Column(
            'rate_limit_per_minute', Integer(), nullable=False,
            server_default='60'))
        batch.add_column(sa.Column(
            'created_by_id', Integer(), sa.ForeignKey('users.id', name='fk_api_tokens_created_by_id')))
    op.create_index('ix_api_tokens_company_id', 'api_tokens',
                    ['company_id'])

    op.create_table(
        'contract_templates',
        sa.Column('name', String(length=200), nullable=False),
        sa.Column('description', Text()),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('source_contract_id', Integer(),
                  sa.ForeignKey('contracts.id', ondelete='SET NULL')),
        sa.Column('is_active', Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column('deleted_at', DateTime()),
        sa.Column('deleted_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('deletion_reason', Text()),
        *_base_cols())
    op.create_index('ix_contract_templates_company_id',
                    'contract_templates', ['company_id'])
    op.create_index('ix_contract_templates_source_contract_id',
                    'contract_templates', ['source_contract_id'])
    op.create_index('ix_contract_templates_deleted_at',
                    'contract_templates', ['deleted_at'])

    op.create_table(
        'contract_acceptance_minutes',
        sa.Column('contract_id', Integer(),
                  sa.ForeignKey('contracts.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('sprint_id', Integer(),
                  sa.ForeignKey('contract_sprints.id',
                                ondelete='SET NULL')),
        sa.Column('payment_id', Integer(),
                  sa.ForeignKey('contract_payments.id',
                                ondelete='SET NULL')),
        sa.Column('number', String(length=40), nullable=False),
        sa.Column('kind', String(length=20), nullable=False,
                  server_default='explicit'),
        sa.Column('accepted_at', DateTime(), nullable=False),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        *_base_cols(),
        sa.UniqueConstraint('company_id', 'number',
                            name='uq_acceptance_minute_number'))
    for col in ('company_id', 'contract_id', 'sprint_id', 'payment_id',
                'number'):
        op.create_index(f'ix_contract_acceptance_minutes_{col}',
                        'contract_acceptance_minutes', [col])

    op.create_table(
        'agent_api_audit_logs',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('token_id', Integer(),
                  sa.ForeignKey('api_tokens.id', ondelete='SET NULL')),
        sa.Column('user_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('method', String(length=10), nullable=False),
        sa.Column('path', String(length=300), nullable=False),
        sa.Column('action', String(length=80)),
        sa.Column('scope', String(length=80)),
        sa.Column('status_code', Integer(), nullable=False,
                  server_default='200'),
        sa.Column('ip', String(length=64)),
        sa.Column('detail', Text()),
        sa.Column('created_at', DateTime(), nullable=False))
    for col in ('company_id', 'token_id', 'user_id', 'action',
                'created_at'):
        op.create_index(f'ix_agent_api_audit_logs_{col}',
                        'agent_api_audit_logs', [col])


def downgrade():
    op.drop_table('agent_api_audit_logs')
    op.drop_table('contract_acceptance_minutes')
    op.drop_table('contract_templates')
    op.drop_column('api_tokens', 'created_by_id')
    op.drop_column('api_tokens', 'rate_limit_per_minute')
    op.drop_column('api_tokens', 'expires_at')
    op.drop_index('ix_api_tokens_company_id', table_name='api_tokens')
    op.drop_column('api_tokens', 'company_id')
    op.drop_column('companies', 'agent_api_enabled')
    op.drop_column('companies', 'contract_email_test_mode')
