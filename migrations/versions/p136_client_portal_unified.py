"""MARSOUD-CLIENT-PORTAL-UNIFIED-01 (Abdelhamid 2026-12-17) — unified
client portal (batch و, item 11 remainder): account home + invite/link
+ unified read view + client support. No online payment.

- companies.client_portal_enabled (default on, preserves the old
  projects-only portal) + client_portal_superadmin_disabled kill
  switch + client_portal_sections CSV (all sections by default)
- invitations.customer_id: client-portal invites issued from a
  customer page link the accepting account to that customer
- client_support_tickets / client_support_comments: customer ↔
  company support, separate from the tenant's Marsoud desk
- plan sub-item backfill for customers.portal_settings +
  customers.client_support (sales module is in every PLAN_SEED
  plan; explicit allowed_subitems lists that already include
  customers.index get both — same lesson as p132–p135). NULL lists
  allow everything.

Revision ID: p136_client_portal_unified
Revises: p135_budgets_variance
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String, Text

revision = "p136_client_portal_unified"
down_revision = "p135_budgets_variance"
branch_labels = None
depends_on = None

_ALL_SECTIONS = "projects,contracts,invoices,quotes,files,support"


def upgrade():
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'client_portal_enabled', Boolean(), nullable=False,
            server_default=sa.true()))
        batch.add_column(sa.Column(
            'client_portal_superadmin_disabled', Boolean(),
            nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column(
            'client_portal_sections', String(length=200),
            nullable=False, server_default=_ALL_SECTIONS))
    with op.batch_alter_table('invitations') as batch:
        batch.add_column(sa.Column(
            'customer_id', Integer(),
            sa.ForeignKey('customers.id',
                              name='fk_invitations_customer_id'),
            nullable=True))
    op.create_index('ix_invitations_customer_id', 'invitations',
                    ['customer_id'])
    op.create_table(
        'client_support_tickets',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('customer_id', Integer(),
                  sa.ForeignKey('customers.id'), nullable=False),
        sa.Column('created_by_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=False),
        sa.Column('title', String(length=200), nullable=False),
        sa.Column('description', Text(), nullable=True),
        sa.Column('status', String(length=30), nullable=False),
        sa.Column('priority', String(length=20), nullable=False),
        sa.Column('assigned_to_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
        sa.Column('resolved_at', DateTime(), nullable=True),
        sa.Column('last_reply_at', DateTime(), nullable=True),
        sa.Column('last_reply_by_client', Boolean(), nullable=False,
                  server_default=sa.true()),
    )
    op.create_index('ix_client_support_tickets_company_id',
                    'client_support_tickets', ['company_id'])
    op.create_index('ix_client_support_tickets_customer_id',
                    'client_support_tickets', ['customer_id'])
    op.create_index('ix_client_support_tickets_status',
                    'client_support_tickets', ['status'])
    op.create_table(
        'client_support_comments',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('ticket_id', Integer(),
                  sa.ForeignKey('client_support_tickets.id',
                                ondelete='CASCADE'), nullable=False),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('customer_id', Integer(),
                  sa.ForeignKey('customers.id'), nullable=False),
        sa.Column('user_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=False),
        sa.Column('content', Text(), nullable=False),
        sa.Column('is_internal', Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column('from_client', Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column('created_at', DateTime(), nullable=False),
    )
    op.create_index('ix_client_support_comments_ticket_id',
                    'client_support_comments', ['ticket_id'])
    op.create_index('ix_client_support_comments_company_id',
                    'client_support_comments', ['company_id'])
    op.create_index('ix_client_support_comments_customer_id',
                    'client_support_comments', ['customer_id'])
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
        changed = False
        if "customers.index" in items:
            for ep in ("customers.portal_settings",
                       "customers.client_support"):
                if ep not in items:
                    items.append(ep)
                    changed = True
        if changed:
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    op.drop_index('ix_client_support_comments_customer_id',
                  table_name='client_support_comments')
    op.drop_index('ix_client_support_comments_company_id',
                  table_name='client_support_comments')
    op.drop_index('ix_client_support_comments_ticket_id',
                  table_name='client_support_comments')
    op.drop_table('client_support_comments')
    op.drop_index('ix_client_support_tickets_status',
                  table_name='client_support_tickets')
    op.drop_index('ix_client_support_tickets_customer_id',
                  table_name='client_support_tickets')
    op.drop_index('ix_client_support_tickets_company_id',
                  table_name='client_support_tickets')
    op.drop_table('client_support_tickets')
    op.drop_index('ix_invitations_customer_id',
                  table_name='invitations')
    with op.batch_alter_table('invitations') as batch:
        batch.drop_column('customer_id')
    with op.batch_alter_table('companies') as batch:
        batch.drop_column('client_portal_sections')
        batch.drop_column('client_portal_superadmin_disabled')
        batch.drop_column('client_portal_enabled')
