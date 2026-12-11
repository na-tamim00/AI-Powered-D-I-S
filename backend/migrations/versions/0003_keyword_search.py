"""Index stored document, page, and invoice text on SQLite."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

INDEXES = {
    "pages": ("page_fts", "id", ("extracted_text",)),
    "invoices": ("invoice_fts", "id", ("invoice_number", "supplier", "customer", "currency")),
}


def upgrade() -> None:
    if op.get_context().dialect.name != "sqlite":
        return
    op.execute("CREATE VIRTUAL TABLE document_fts USING fts5(entity_id UNINDEXED, original_filename)")
    op.execute("INSERT INTO document_fts SELECT id, original_filename FROM documents")
    op.execute(
        "CREATE TRIGGER document_fts_insert AFTER INSERT ON documents BEGIN "
        "INSERT INTO document_fts VALUES (new.id, new.original_filename); END"
    )
    op.execute(
        "CREATE TRIGGER document_fts_delete AFTER DELETE ON documents BEGIN "
        "DELETE FROM document_fts WHERE entity_id = old.id; END"
    )
    op.execute(
        "CREATE TRIGGER document_fts_update AFTER UPDATE OF original_filename ON documents BEGIN "
        "UPDATE document_fts SET original_filename = new.original_filename WHERE entity_id = old.id; END"
    )
    for table, (index, key, columns) in INDEXES.items():
        body = ", ".join(columns)
        values = ", ".join(f"new.{column}" for column in columns)
        op.execute(f"CREATE VIRTUAL TABLE {index} USING fts5({body}, tokenize='unicode61')")
        op.execute(f"INSERT INTO {index}(rowid, {body}) SELECT {key}, {body} FROM {table}")
        op.execute(
            f"CREATE TRIGGER {index}_insert AFTER INSERT ON {table} BEGIN "
            f"INSERT INTO {index}(rowid, {body}) VALUES (new.{key}, {values}); END"
        )
        op.execute(
            f"CREATE TRIGGER {index}_delete AFTER DELETE ON {table} BEGIN "
            f"DELETE FROM {index} WHERE rowid = old.{key}; END"
        )
        op.execute(
            f"CREATE TRIGGER {index}_update AFTER UPDATE OF {body} ON {table} BEGIN "
            f"DELETE FROM {index} WHERE rowid = old.{key}; "
            f"INSERT INTO {index}(rowid, {body}) VALUES (new.{key}, {values}); END"
        )


def downgrade() -> None:
    if op.get_context().dialect.name != "sqlite":
        return
    for index in ("document_fts", *(row[0] for row in INDEXES.values())):
        for operation in ("update", "delete", "insert"):
            op.execute(f"DROP TRIGGER {index}_{operation}")
        op.execute(f"DROP TABLE {index}")
