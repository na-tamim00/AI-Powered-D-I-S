from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from ..models import Invoice
from .reconciliation import ReconcileInput, reconcile
from .search import search

router = APIRouter(prefix="/api/v1", tags=["discovery"])


@router.get("/search")
def keyword_search(
    request: Request, q: Annotated[str, Query(min_length=1, max_length=160)],
    scope: Literal["documents", "invoices"] = "documents",
    mode: Literal["keyword", "semantic"] = "keyword",
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    with request.app.state.sessions.begin() as session:
        if session.bind.dialect.name != "sqlite":
            raise HTTPException(501, "KEYWORD_SEARCH_REQUIRES_SQLITE")
        return search(session, q, scope, page, page_size, mode)


@router.post("/reconciliation")
def compare_invoices(request: Request, body: ReconcileInput) -> dict:
    if body.left_invoice_id == body.right_invoice_id:
        raise HTTPException(422, "DISTINCT_INVOICES_REQUIRED")
    with request.app.state.sessions.begin() as session:
        left = session.get(Invoice, body.left_invoice_id)
        right = session.get(Invoice, body.right_invoice_id)
        if left is None or right is None:
            raise HTTPException(404, "INVOICE_NOT_FOUND")
        return reconcile(session, left, right, request.app.state.settings)
