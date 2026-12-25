from __future__ import annotations

from fastapi import APIRouter, HTTPException

from econsight.api.schemas import RAGRequest, RAGResponse
from econsight.rag.query_engine import RAGUnavailableError, answer

router = APIRouter()


@router.post("/rag/query", response_model=RAGResponse)
async def query_rag(body: RAGRequest) -> RAGResponse:
    try:
        return await answer(body.question)
    except RAGUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail="The AI service is temporarily unavailable. Please try again later.",
        ) from exc
