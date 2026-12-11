from typing import Any

from ..models import Document


def document_summary(document: Document) -> dict[str, Any]:
    return {
        "id": document.id, "filename": document.original_filename, "status": document.status,
        "mime_type": document.mime_type, "size_bytes": document.size_bytes, "batch_id": document.batch_id,
        "page_count": document.page_count, "pages_done": document.pages_done,
        "error_code": document.error_code, "error_message": document.error_message,
        "created_at": document.created_at, "updated_at": document.updated_at,
        "processing_ms": document.processing_ms,
    }
