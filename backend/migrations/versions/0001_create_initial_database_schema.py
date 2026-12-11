"""create initial database schema

Revision ID: 0001
Revises: None
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0001'
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'audit_log',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('entity_type', sa.String(length=64), nullable=False),
        sa.Column('entity_id', sa.String(length=64), nullable=False),
        sa.Column('action', sa.String(length=64), nullable=False),
        sa.Column('actor', sa.String(length=128), nullable=False),
        sa.Column('details', sa.JSON(), nullable=False),
        sa.Column('timestamp', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_log'))
    )
    op.create_index('ix_audit_log_entity', 'audit_log', ['entity_type', 'entity_id', 'timestamp'], unique=False)
    op.create_index(op.f('ix_audit_log_timestamp'), 'audit_log', ['timestamp'], unique=False)

    op.create_table(
        'documents',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('sha256', sa.String(length=64), nullable=False),
        sa.Column('original_filename', sa.Text(), nullable=False),
        sa.Column('stored_path', sa.Text(), nullable=False),
        sa.Column('mime_type', sa.String(length=128), nullable=False),
        sa.Column('extension', sa.String(length=12), nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='pending', nullable=False),
        sa.Column('page_count', sa.Integer(), nullable=True),
        sa.Column('pages_done', sa.Integer(), server_default='0', nullable=False),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('batch_id', sa.Uuid(), nullable=True),
        sa.Column('processing_ms', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint('length(sha256) = 64', name=op.f('ck_documents_sha256_length')),
        sa.CheckConstraint('pages_done >= 0 AND (page_count IS NULL OR pages_done <= page_count)', name=op.f('ck_documents_page_progress')),
        sa.CheckConstraint('processing_ms >= 0', name=op.f('ck_documents_nonnegative_processing_ms')),
        sa.CheckConstraint('size_bytes >= 0', name=op.f('ck_documents_nonnegative_size')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_documents')),
        sa.UniqueConstraint('sha256', name=op.f('uq_documents_sha256'))
    )
    op.create_index(op.f('ix_documents_batch_id'), 'documents', ['batch_id'], unique=False)
    op.create_index('ix_documents_status_created_at', 'documents', ['status', 'created_at'], unique=False)

    op.create_table(
        'invoices',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Uuid(), nullable=False),
        sa.Column('segment_start_page', sa.Integer(), nullable=True),
        sa.Column('segment_end_page', sa.Integer(), nullable=True),
        sa.Column('invoice_number', sa.String(length=128), nullable=True),
        sa.Column('invoice_date', sa.Date(), nullable=True),
        sa.Column('supplier', sa.String(length=255), nullable=True),
        sa.Column('customer', sa.String(length=255), nullable=True),
        sa.Column('subtotal', sa.Text(), nullable=True),
        sa.Column('tax', sa.Text(), nullable=True),
        sa.Column('total', sa.Text(), nullable=True),
        sa.Column('currency', sa.String(length=3), nullable=True),
        sa.Column('extractor', sa.String(length=64), nullable=False),
        sa.Column('model', sa.String(length=128), nullable=True),
        sa.Column('prompt_version', sa.String(length=64), nullable=True),
        sa.Column('review_status', sa.String(length=32), server_default='pending', nullable=False),
        sa.Column('field_metadata', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint('(segment_start_page IS NULL AND segment_end_page IS NULL) OR (segment_start_page IS NOT NULL AND segment_end_page IS NOT NULL AND segment_start_page >= 1 AND segment_end_page >= segment_start_page)', name=op.f('ck_invoices_segment_bounds')),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], name=op.f('fk_invoices_document_id_documents'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_invoices'))
    )
    op.create_index(op.f('ix_invoices_document_id'), 'invoices', ['document_id'], unique=False)
    op.create_index(op.f('ix_invoices_invoice_date'), 'invoices', ['invoice_date'], unique=False)
    op.create_index(op.f('ix_invoices_invoice_number'), 'invoices', ['invoice_number'], unique=False)
    op.create_index(op.f('ix_invoices_review_status'), 'invoices', ['review_status'], unique=False)
    op.create_index('ix_invoices_supplier_number', 'invoices', ['supplier', 'invoice_number'], unique=False)

    op.create_table(
        'jobs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('type', sa.String(length=64), nullable=False),
        sa.Column('document_id', sa.Uuid(), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='queued', nullable=False),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('max_attempts', sa.Integer(), server_default='1', nullable=False),
        sa.Column('run_after', sa.DateTime(), nullable=False),
        sa.Column('locked_at', sa.DateTime(), nullable=True),
        sa.Column('locked_by', sa.String(length=128), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint('(locked_at IS NULL AND locked_by IS NULL) OR (locked_at IS NOT NULL AND locked_by IS NOT NULL)', name=op.f('ck_jobs_lock_pair')),
        sa.CheckConstraint('max_attempts >= 1 AND attempts >= 0 AND attempts <= max_attempts', name=op.f('ck_jobs_attempt_bounds')),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], name=op.f('fk_jobs_document_id_documents'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_jobs'))
    )
    op.create_index(op.f('ix_jobs_document_id'), 'jobs', ['document_id'], unique=False)
    op.create_index('ix_jobs_status_run_after_id', 'jobs', ['status', 'run_after', 'id'], unique=False)

    op.create_table(
        'pages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Uuid(), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('extraction_method', sa.String(length=32), nullable=False),
        sa.Column('extracted_text', sa.Text(), nullable=False),
        sa.Column('char_count', sa.Integer(), nullable=False),
        sa.Column('ocr_confidence', sa.Float(), nullable=True),
        sa.Column('flags', sa.JSON(), nullable=False),
        sa.Column('source_metadata', sa.JSON(), nullable=False),
        sa.CheckConstraint('ocr_confidence BETWEEN 0 AND 1', name=op.f('ck_pages_ocr_confidence_range')),
        sa.CheckConstraint('page_number >= 1 AND char_count >= 0', name=op.f('ck_pages_page_and_count')),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], name=op.f('fk_pages_document_id_documents'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_pages')),
        sa.UniqueConstraint('document_id', 'page_number', name=op.f('uq_pages_document_id'))
    )
    op.create_table(
        'corrections',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('invoice_id', sa.Integer(), nullable=False),
        sa.Column('field', sa.String(length=128), nullable=False),
        sa.Column('old_value', sa.Text(), nullable=True),
        sa.Column('new_value', sa.Text(), nullable=True),
        sa.Column('actor', sa.String(length=128), nullable=False),
        sa.Column('timestamp', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['invoice_id'], ['invoices.id'], name=op.f('fk_corrections_invoice_id_invoices'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_corrections'))
    )
    op.create_index('ix_corrections_invoice_timestamp', 'corrections', ['invoice_id', 'timestamp'], unique=False)

    op.create_table(
        'line_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('invoice_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('quantity', sa.Text(), nullable=True),
        sa.Column('unit_price', sa.Text(), nullable=True),
        sa.Column('amount', sa.Text(), nullable=True),
        sa.Column('tax_rate', sa.Text(), nullable=True),
        sa.Column('page', sa.Integer(), nullable=True),
        sa.Column('evidence', sa.Text(), nullable=True),
        sa.Column('confidence', sa.Float(), nullable=True),
        sa.Column('field_metadata', sa.JSON(), nullable=False),
        sa.CheckConstraint('confidence BETWEEN 0 AND 1', name=op.f('ck_line_items_confidence_range')),
        sa.CheckConstraint('position >= 1 AND (page IS NULL OR page >= 1)', name=op.f('ck_line_items_position_and_page')),
        sa.ForeignKeyConstraint(['invoice_id'], ['invoices.id'], name=op.f('fk_line_items_invoice_id_invoices'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_line_items')),
        sa.UniqueConstraint('invoice_id', 'position', name=op.f('uq_line_items_invoice_id'))
    )
    op.create_table(
        'processing_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('document_id', sa.Uuid(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=True),
        sa.Column('event_type', sa.String(length=64), nullable=False),
        sa.Column('details', sa.JSON(), nullable=False),
        sa.Column('timestamp', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], name=op.f('fk_processing_events_document_id_documents'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name=op.f('fk_processing_events_job_id_jobs'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_processing_events'))
    )
    op.create_index('ix_processing_events_document_timestamp', 'processing_events', ['document_id', 'timestamp'], unique=False)
    op.create_index(op.f('ix_processing_events_job_id'), 'processing_events', ['job_id'], unique=False)

    op.create_table(
        'validation_issues',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('invoice_id', sa.Integer(), nullable=False),
        sa.Column('rule_code', sa.String(length=64), nullable=False),
        sa.Column('severity', sa.String(length=16), nullable=False),
        sa.Column('field', sa.String(length=128), nullable=True),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('expected', sa.Text(), nullable=True),
        sa.Column('actual', sa.Text(), nullable=True),
        sa.Column('resolved', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('resolved_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['invoice_id'], ['invoices.id'], name=op.f('fk_validation_issues_invoice_id_invoices'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_validation_issues'))
    )
    op.create_index('ix_validation_issues_invoice_resolved', 'validation_issues', ['invoice_id', 'resolved'], unique=False)
    op.create_index(op.f('ix_validation_issues_rule_code'), 'validation_issues', ['rule_code'], unique=False)


def downgrade() -> None:
    op.drop_table('validation_issues')
    op.drop_table('processing_events')
    op.drop_table('line_items')
    op.drop_table('corrections')
    op.drop_table('pages')
    op.drop_table('jobs')
    op.drop_table('invoices')
    op.drop_table('documents')
    op.drop_table('audit_log')
