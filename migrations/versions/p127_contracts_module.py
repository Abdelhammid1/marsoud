"""MARSOUD-CONTRACTS-01 (Abdelhamid 2026-12-17) — contracts module tables + tasks.task_type.

Revision ID: p127_contracts_module
Revises: p126_invoice_integrations
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, Date, DateTime, Enum, Integer, JSON, Numeric, String, Text

revision = "p127_contracts_module"
down_revision = "p126_invoice_integrations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('contracts',
        sa.Column('customer_id', Integer(), sa.ForeignKey('customers.id'), nullable=False),
        sa.Column('project_id', Integer(), sa.ForeignKey('projects.id')),
        sa.Column('title', String(length=200), nullable=False),
        sa.Column('contract_number', String(length=50)),
        sa.Column('value', Numeric(precision=14, scale=2), nullable=False),
        sa.Column('currency', String(length=10), nullable=False),
        sa.Column('start_date', Date(), nullable=False),
        sa.Column('status', Enum('DRAFT', 'ACTIVE', 'PAUSED', 'COMPLETED', 'TERMINATED', name='contractstatus'), nullable=False),
        sa.Column('review_days', Integer(), nullable=False),
        sa.Column('rereview_days', Integer(), nullable=False),
        sa.Column('implicit_acceptance_enabled', Boolean(), nullable=False),
        sa.Column('notify_client', Boolean(), nullable=False),
        sa.Column('notify_emails', Text()),
        sa.Column('notes', Text()),
        sa.Column('document_url', String(length=500)),
        sa.Column('deleted_at', DateTime()),
        sa.Column('deleted_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('deletion_reason', Text()),
        sa.Column('archived_at', DateTime()),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_contracts_customer_id", 'contracts', ['customer_id'])
    op.create_index("ix_contracts_project_id", 'contracts', ['project_id'])
    op.create_index("ix_contracts_contract_number", 'contracts', ['contract_number'])
    op.create_index("ix_contracts_status", 'contracts', ['status'])
    op.create_index("ix_contracts_deleted_at", 'contracts', ['deleted_at'])
    op.create_index("ix_contracts_archived_at", 'contracts', ['archived_at'])
    op.create_index("ix_contracts_company_id", 'contracts', ['company_id'])
    op.create_table('contract_sprints',
        sa.Column('contract_id', Integer(), sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('milestone_id', Integer(), sa.ForeignKey('milestones.id')),
        sa.Column('seq', Integer(), nullable=False),
        sa.Column('title', String(length=200), nullable=False),
        sa.Column('goal', Text()),
        sa.Column('duration_days', Integer(), nullable=False),
        sa.Column('baseline_start', Date()),
        sa.Column('baseline_end', Date()),
        sa.Column('forecast_start', Date()),
        sa.Column('forecast_end', Date()),
        sa.Column('status', Enum('PLANNED', 'IN_PROGRESS', 'DELIVERED', 'IN_REVIEW', 'REWORK', 'ACCEPTED', 'CANCELLED', name='sprintstatus'), nullable=False),
        sa.Column('accepted_at', DateTime()),
        sa.Column('accepted_by', String(length=20)),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_contract_sprints_contract_id", 'contract_sprints', ['contract_id'])
    op.create_index("ix_contract_sprints_status", 'contract_sprints', ['status'])
    op.create_index("ix_contract_sprints_company_id", 'contract_sprints', ['company_id'])
    op.create_table('sprint_acceptance_items',
        sa.Column('sprint_id', Integer(), sa.ForeignKey('contract_sprints.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', Integer(), nullable=False),
        sa.Column('text', Text(), nullable=False),
        sa.Column('is_met', Boolean(), nullable=False),
        sa.Column('met_at', DateTime()),
        sa.Column('met_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('note', Text()),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_sprint_acceptance_items_sprint_id", 'sprint_acceptance_items', ['sprint_id'])
    op.create_index("ix_sprint_acceptance_items_company_id", 'sprint_acceptance_items', ['company_id'])
    op.create_table('contract_payments',
        sa.Column('contract_id', Integer(), sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sprint_id', Integer(), sa.ForeignKey('contract_sprints.id', ondelete='SET NULL')),
        sa.Column('title', String(length=200), nullable=False),
        sa.Column('percent', Numeric(precision=5, scale=2)),
        sa.Column('amount', Numeric(precision=14, scale=2), nullable=False),
        sa.Column('trigger', String(length=20), nullable=False),
        sa.Column('due_date', Date()),
        sa.Column('status', Enum('SCHEDULED', 'DUE', 'INVOICED', 'PAID', 'WAIVED', name='paymentstatus'), nullable=False),
        sa.Column('invoice_id', Integer(), sa.ForeignKey('invoices.id')),
        sa.Column('paid_at', DateTime()),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_contract_payments_contract_id", 'contract_payments', ['contract_id'])
    op.create_index("ix_contract_payments_sprint_id", 'contract_payments', ['sprint_id'])
    op.create_index("ix_contract_payments_status", 'contract_payments', ['status'])
    op.create_index("ix_contract_payments_company_id", 'contract_payments', ['company_id'])
    op.create_table('contract_deliveries',
        sa.Column('sprint_id', Integer(), sa.ForeignKey('contract_sprints.id', ondelete='CASCADE'), nullable=False),
        sa.Column('cycle_no', Integer(), nullable=False),
        sa.Column('delivered_at', DateTime(), nullable=False),
        sa.Column('review_deadline', Date()),
        sa.Column('client_replied_at', DateTime()),
        sa.Column('reply_type', String(length=20)),
        sa.Column('issues_text', Text()),
        sa.Column('classification', String(length=20)),
        sa.Column('fix_days', Integer()),
        sa.Column('fix_deadline', Date()),
        sa.Column('status', Enum('IN_REVIEW', 'ISSUES_RECEIVED', 'IN_REWORK', 'ACCEPTED', 'SUPERSEDED', name='deliverystatus'), nullable=False),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_contract_deliveries_sprint_id", 'contract_deliveries', ['sprint_id'])
    op.create_index("ix_contract_deliveries_status", 'contract_deliveries', ['status'])
    op.create_index("ix_contract_deliveries_company_id", 'contract_deliveries', ['company_id'])
    op.create_table('contract_change_requests',
        sa.Column('contract_id', Integer(), sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sprint_id', Integer(), sa.ForeignKey('contract_sprints.id', ondelete='SET NULL')),
        sa.Column('title', String(length=200), nullable=False),
        sa.Column('description', Text()),
        sa.Column('days_impact', Integer(), nullable=False),
        sa.Column('value_impact', Numeric(precision=14, scale=2), nullable=False),
        sa.Column('status', Enum('PROPOSED', 'APPROVED', 'REJECTED', name='changerequeststatus'), nullable=False),
        sa.Column('decided_at', DateTime()),
        sa.Column('decided_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_contract_change_requests_contract_id", 'contract_change_requests', ['contract_id'])
    op.create_index("ix_contract_change_requests_sprint_id", 'contract_change_requests', ['sprint_id'])
    op.create_index("ix_contract_change_requests_status", 'contract_change_requests', ['status'])
    op.create_index("ix_contract_change_requests_company_id", 'contract_change_requests', ['company_id'])
    op.create_table('contract_events',
        sa.Column('contract_id', Integer(), sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sprint_id', Integer(), sa.ForeignKey('contract_sprints.id', ondelete='SET NULL')),
        sa.Column('event_type', String(length=50), nullable=False),
        sa.Column('actor', String(length=20), nullable=False),
        sa.Column('occurred_at', DateTime(), nullable=False),
        sa.Column('days_impact', Integer(), nullable=False),
        sa.Column('cause', String(length=40)),
        sa.Column('summary', Text(), nullable=False),
        sa.Column('meta', sa.JSON()),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_contract_events_contract_id", 'contract_events', ['contract_id'])
    op.create_index("ix_contract_events_sprint_id", 'contract_events', ['sprint_id'])
    op.create_index("ix_contract_events_event_type", 'contract_events', ['event_type'])
    op.create_index("ix_contract_events_company_id", 'contract_events', ['company_id'])
    op.create_table('contract_email_log',
        sa.Column('contract_id', Integer(), sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sprint_id', Integer(), sa.ForeignKey('contract_sprints.id', ondelete='SET NULL')),
        sa.Column('event_type', String(length=50), nullable=False),
        sa.Column('recipient', String(length=300), nullable=False),
        sa.Column('subject', String(length=300), nullable=False),
        sa.Column('status', String(length=20), nullable=False),
        sa.Column('error', Text()),
        sa.Column('sent_at', DateTime(), nullable=False),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
    )
    op.create_index("ix_contract_email_log_contract_id", 'contract_email_log', ['contract_id'])
    op.create_index("ix_contract_email_log_sprint_id", 'contract_email_log', ['sprint_id'])
    op.create_index("ix_contract_email_log_event_type", 'contract_email_log', ['event_type'])
    op.create_index("ix_contract_email_log_company_id", 'contract_email_log', ['company_id'])
    op.create_table('contract_reminders_sent',
        sa.Column('contract_id', Integer(), sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('delivery_id', Integer(), sa.ForeignKey('contract_deliveries.id', ondelete='CASCADE')),
        sa.Column('kind', String(length=40), nullable=False),
        sa.Column('threshold', String(length=40), nullable=False),
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('created_by_id', Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.Column('updated_at', DateTime(), nullable=False),
        sa.UniqueConstraint('delivery_id', 'kind', 'threshold', name='uq_contract_reminder'),
    )
    op.create_index("ix_contract_reminders_sent_contract_id", 'contract_reminders_sent', ['contract_id'])
    op.create_index("ix_contract_reminders_sent_delivery_id", 'contract_reminders_sent', ['delivery_id'])
    op.create_index("ix_contract_reminders_sent_company_id", 'contract_reminders_sent', ['company_id'])
    op.add_column("tasks", sa.Column("task_type", sa.String(20), nullable=True))
    op.create_index("ix_tasks_task_type", "tasks", ["task_type"])


def downgrade():
    op.drop_index("ix_tasks_task_type", table_name="tasks")
    op.drop_column("tasks", "task_type")
    op.drop_table('contract_reminders_sent')
    op.drop_table('contract_email_log')
    op.drop_table('contract_events')
    op.drop_table('contract_change_requests')
    op.drop_table('contract_deliveries')
    op.drop_table('contract_payments')
    op.drop_table('sprint_acceptance_items')
    op.drop_table('contract_sprints')
    op.drop_table('contracts')
