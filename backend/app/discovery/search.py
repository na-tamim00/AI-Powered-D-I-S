from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import Document, Invoice
from ..workflow.documents import document_summary
from .concepts import concept_query

DOCUMENTS = """
SELECT d.id AS entity_id, d.created_at
FROM document_fts JOIN documents AS d ON d.id = document_fts.entity_id
WHERE document_fts MATCH :query
UNION
SELECT d.id, d.created_at
FROM page_fts JOIN pages AS p ON p.id = page_fts.rowid
JOIN documents AS d ON d.id = p.document_id
WHERE page_fts MATCH :query
UNION
SELECT d.id, d.created_at
FROM invoice_fts JOIN invoices AS i ON i.id = invoice_fts.rowid
JOIN documents AS d ON d.id = i.document_id
WHERE invoice_fts MATCH :query
"""
INVOICES = """
SELECT i.id AS entity_id, i.created_at
FROM invoice_fts JOIN invoices AS i ON i.id = invoice_fts.rowid
WHERE invoice_fts MATCH :query
"""


def literal_query(query: str) -> str:
    words = [word for word in query.split() if any(char.isalnum() for char in word)]
    return " AND ".join('"' + word.replace('"', '""') + '"' for word in words)


def search(session: Session, query: str, scope: str, page: int, page_size: int, mode: str = "keyword") -> dict:
    expression = concept_query(query) if mode == "semantic" else literal_query(query)
    body = DOCUMENTS if scope == "documents" else INVOICES
    params = {"query": expression, "limit": page_size, "offset": (page - 1) * page_size}
    rows = []
    total = 0
    if expression:
        total = session.scalar(text(f"SELECT count(*) FROM ({body}) AS results"), params)
        ids = session.execute(text(f"SELECT entity_id FROM ({body}) AS results "
                                   "ORDER BY created_at DESC, entity_id DESC LIMIT :limit OFFSET :offset"),
                              params).scalars()
        for identifier in ids:
            if scope == "documents":
                rows.append(document_summary(session.get_one(Document, UUID(identifier))))
            else:
                invoice = session.get_one(Invoice, identifier)
                rows.append({
                    "invoice_id": invoice.id, "document_id": invoice.document_id,
                    "invoice_number": invoice.invoice_number, "supplier": invoice.supplier,
                    "currency": invoice.currency, "review_status": invoice.review_status,
                })
    return {"scope": scope, "items": rows, "total": total, "page": page, "page_size": page_size}
