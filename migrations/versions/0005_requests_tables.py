"""Service requests tables (step 6 of docs/setup.md, first part).

Creates schema `requests` with service_requests and request_events (the timeline).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-07 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE SCHEMA IF NOT EXISTS requests')
    op.create_table('service_requests',
    sa.Column('number', sa.String(length=30), nullable=False),
    sa.Column('fiscal_year_id', sa.Uuid(), nullable=False),
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('site_id', sa.Uuid(), nullable=True),
    sa.Column('service_id', sa.Uuid(), nullable=False),
    sa.Column('form_version', sa.Integer(), nullable=True),
    sa.Column('answers', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('priority', sa.String(length=10), nullable=False),
    sa.Column('channel', sa.String(length=10), nullable=False),
    sa.Column('requested_date', sa.Date(), nullable=True),
    sa.Column('scheduled_date', sa.Date(), nullable=True),
    sa.Column('assigned_to', sa.Uuid(), nullable=True),
    sa.Column('contact_name', sa.String(length=200), nullable=True),
    sa.Column('contact_phone', sa.String(length=40), nullable=True),
    sa.Column('contact_email', sa.String(length=254), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('cancel_reason', sa.Text(), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ip', sa.String(length=45), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_by', sa.Uuid(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['fiscal_year_id'], ['core.fiscal_years.id'], name=op.f('fk_service_requests_fiscal_year_id_fiscal_years')),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.customers.id'], name=op.f('fk_service_requests_customer_id_customers')),
    sa.ForeignKeyConstraint(['site_id'], ['customers.sites.id'], name=op.f('fk_service_requests_site_id_sites')),
    sa.ForeignKeyConstraint(['service_id'], ['services.services.id'], name=op.f('fk_service_requests_service_id_services')),
    sa.ForeignKeyConstraint(['assigned_to'], ['identity.users.id'], name=op.f('fk_service_requests_assigned_to_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_service_requests')),
    sa.UniqueConstraint('number', name=op.f('uq_service_requests_number')),
    schema='requests'
    )
    op.create_index('ix_requests_service_requests_status', 'service_requests', ['status'], unique=False, schema='requests')
    op.create_index('ix_requests_service_requests_customer_id', 'service_requests', ['customer_id'], unique=False, schema='requests')
    op.create_index('ix_requests_service_requests_service_id', 'service_requests', ['service_id'], unique=False, schema='requests')
    op.create_index('ix_requests_service_requests_assigned_to', 'service_requests', ['assigned_to'], unique=False, schema='requests')
    op.create_index('ix_requests_service_requests_created_at', 'service_requests', ['created_at'], unique=False, schema='requests')
    op.create_index('ix_requests_service_requests_ip_created_at', 'service_requests', ['ip', 'created_at'], unique=False, schema='requests')
    op.create_table('request_events',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('request_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('from_status', sa.String(length=20), nullable=True),
    sa.Column('to_status', sa.String(length=20), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('actor_id', sa.Uuid(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['request_id'], ['requests.service_requests.id'], name=op.f('fk_request_events_request_id_service_requests'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['actor_id'], ['identity.users.id'], name=op.f('fk_request_events_actor_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_request_events')),
    schema='requests'
    )
    op.create_index('ix_requests_request_events_request_id_at', 'request_events', ['request_id', 'at'], unique=False, schema='requests')


def downgrade() -> None:
    op.drop_index('ix_requests_request_events_request_id_at', table_name='request_events', schema='requests')
    op.drop_table('request_events', schema='requests')
    op.drop_index('ix_requests_service_requests_ip_created_at', table_name='service_requests', schema='requests')
    op.drop_index('ix_requests_service_requests_created_at', table_name='service_requests', schema='requests')
    op.drop_index('ix_requests_service_requests_assigned_to', table_name='service_requests', schema='requests')
    op.drop_index('ix_requests_service_requests_service_id', table_name='service_requests', schema='requests')
    op.drop_index('ix_requests_service_requests_customer_id', table_name='service_requests', schema='requests')
    op.drop_index('ix_requests_service_requests_status', table_name='service_requests', schema='requests')
    op.drop_table('service_requests', schema='requests')
    op.execute('DROP SCHEMA IF EXISTS requests')
