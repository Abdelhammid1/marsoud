"""MARSOUD-LEADS-AUTOMATION-01 (Abdelhamid 2026-12-17) — lead
follow-up automation (batch C, item 9) + WhatsApp username.

- leads.whatsapp_username / customers.whatsapp_username (no @)
- leads.lost_reason_code (controlled, groupable; free text kept)
- companies lead_auto_* thresholds + superadmin kill switch
- lead_reminder_logs dedup ledger (unique dedupe_key)
- plan sub-item backfill for leads.automation_settings

Revision ID: p133_leads_automation
Revises: p132_accounting_period_close
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Integer, String

revision = "p133_leads_automation"
down_revision = "p132_accounting_period_close"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('leads') as batch:
        batch.add_column(sa.Column(
            'whatsapp_username', String(length=35), nullable=True))
        batch.add_column(sa.Column(
            'lost_reason_code', String(length=40), nullable=True))
    op.create_index('ix_leads_whatsapp_username', 'leads',
                    ['whatsapp_username'])
    op.create_index('ix_leads_lost_reason_code', 'leads',
                    ['lost_reason_code'])
    with op.batch_alter_table('customers') as batch:
        batch.add_column(sa.Column(
            'whatsapp_username', String(length=35), nullable=True))
    op.create_index('ix_customers_whatsapp_username', 'customers',
                    ['whatsapp_username'])
    with op.batch_alter_table('companies') as batch:
        batch.add_column(sa.Column(
            'lead_auto_enabled', Boolean(), nullable=False,
            server_default=sa.true()))
        batch.add_column(sa.Column(
            'lead_auto_superadmin_disabled', Boolean(), nullable=False,
            server_default=sa.false()))
        batch.add_column(sa.Column(
            'lead_first_response_hours', Integer(), nullable=False,
            server_default='4'))
        batch.add_column(sa.Column(
            'lead_followup_grace_hours', Integer(), nullable=False,
            server_default='24'))
        batch.add_column(sa.Column(
            'lead_stale_days', Integer(), nullable=False,
            server_default='7'))
        batch.add_column(sa.Column(
            'lead_meeting_reminder_hours', Integer(), nullable=False,
            server_default='24'))
        batch.add_column(sa.Column(
            'lead_escalation_hours', Integer(), nullable=False,
            server_default='24'))
        batch.add_column(sa.Column(
            'lead_work_start', String(length=5), nullable=False,
            server_default='09:00'))
        batch.add_column(sa.Column(
            'lead_work_end', String(length=5), nullable=False,
            server_default='18:00'))
    op.create_table(
        'lead_reminder_logs',
        sa.Column('id', Integer(), primary_key=True),
        sa.Column('company_id', Integer(),
                  sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('lead_id', Integer(),
                  sa.ForeignKey('leads.id'), nullable=False),
        sa.Column('kind', String(length=40), nullable=False),
        sa.Column('dedupe_key', String(length=200), nullable=False),
        sa.Column('recipient_id', Integer(),
                  sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', DateTime(), nullable=False),
        sa.UniqueConstraint('dedupe_key',
                            name='uq_lead_reminder_logs_dedupe_key'),
    )
    op.create_index('ix_lead_reminder_logs_company_id',
                    'lead_reminder_logs', ['company_id'])
    op.create_index('ix_lead_reminder_logs_lead_id',
                    'lead_reminder_logs', ['lead_id'])
    op.create_index('ix_lead_reminder_logs_kind',
                    'lead_reminder_logs', ['kind'])
    op.create_index('ix_lead_reminder_logs_created_at',
                    'lead_reminder_logs', ['created_at'])
    # New sub-item: plans with an explicit allowed_subitems list that
    # already include the leads page get the automation settings page
    # too (same lesson as p132). NULL lists allow everything.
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
        if ("leads.index" in items
                and "leads.automation_settings" not in items):
            items.append("leads.automation_settings")
            bind.execute(
                sa.text("UPDATE plans SET allowed_subitems = :v "
                        "WHERE id = :id"),
                {"v": json.dumps(items), "id": plan_id})


def downgrade():
    for idx in ('ix_lead_reminder_logs_created_at',
                'ix_lead_reminder_logs_kind',
                'ix_lead_reminder_logs_lead_id',
                'ix_lead_reminder_logs_company_id'):
        op.drop_index(idx, table_name='lead_reminder_logs')
    op.drop_table('lead_reminder_logs')
    with op.batch_alter_table('companies') as batch:
        for col in ('lead_work_end', 'lead_work_start',
                    'lead_escalation_hours',
                    'lead_meeting_reminder_hours', 'lead_stale_days',
                    'lead_followup_grace_hours',
                    'lead_first_response_hours',
                    'lead_auto_superadmin_disabled',
                    'lead_auto_enabled'):
            batch.drop_column(col)
    op.drop_index('ix_customers_whatsapp_username',
                  table_name='customers')
    with op.batch_alter_table('customers') as batch:
        batch.drop_column('whatsapp_username')
    op.drop_index('ix_leads_lost_reason_code', table_name='leads')
    op.drop_index('ix_leads_whatsapp_username', table_name='leads')
    with op.batch_alter_table('leads') as batch:
        batch.drop_column('lost_reason_code')
        batch.drop_column('whatsapp_username')
