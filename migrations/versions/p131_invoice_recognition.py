"""MARSOUD-INVOICE-RECOGNITION-01 (Abdelhamid 2026-12-17) — sent
invoices post no journal until first payment (option أ): company
recognition-basis setting + per-invoice snapshot/recognition state.
Columns only; existing posted invoices keep NULL basis = recognised
at send, untouched.

Revision ID: p131_invoice_recognition
Revises: p130_contracts_digest
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import DateTime, Numeric, String

revision = "p131_invoice_recognition"
down_revision = "p130_contracts_digest"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'invoice_recognition_basis', String(length=20),
            nullable=False, server_default='first_payment'))
    with op.batch_alter_table('invoices') as batch:
        batch.add_column(sa.Column(
            'recognition_basis', String(length=20)))
        batch.add_column(sa.Column(
            'recognized_amount', Numeric(15, 4), nullable=False,
            server_default='0'))
        batch.add_column(sa.Column('recognized_at', DateTime()))
        batch.add_column(sa.Column(
            'recognized_cogs_amount', Numeric(15, 4), nullable=False,
            server_default='0'))
        batch.add_column(sa.Column(
            'pending_credit_amount', Numeric(15, 4), nullable=False,
            server_default='0'))
        batch.add_column(sa.Column(
            'recognized_revenue_amount', Numeric(15, 4), nullable=False,
            server_default='0'))
        batch.add_column(sa.Column(
            'recognized_tax_amount', Numeric(15, 4), nullable=False,
            server_default='0'))
        batch.add_column(sa.Column(
            'paid_amount_before_void', Numeric(15, 4)))
    op.create_index('ix_invoices_recognition_basis', 'invoices',
                    ['recognition_basis'])


def downgrade():
    op.drop_index('ix_invoices_recognition_basis', table_name='invoices')
    with op.batch_alter_table('invoices') as batch:
        batch.drop_column('paid_amount_before_void')
        batch.drop_column('recognized_tax_amount')
        batch.drop_column('recognized_revenue_amount')
        batch.drop_column('pending_credit_amount')
        batch.drop_column('recognized_cogs_amount')
        batch.drop_column('recognized_at')
        batch.drop_column('recognized_amount')
        batch.drop_column('recognition_basis')
    with op.batch_alter_table('companies') as batch:
        batch.drop_column('invoice_recognition_basis')
