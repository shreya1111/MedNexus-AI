"""
Search API endpoints.

Handles knowledge base search requests.
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.limiter import limiter
from app.database.session import get_db
from app.schemas.search import (
    SearchRequest,
    SearchResponse,
    HybridSearchRequest,
)
from app.services.search_service import SearchService
from app.dependencies.auth import get_current_active_user
from app.database.models import User


router = APIRouter(prefix="/search", tags=["Search"])


@router.post("/vector", response_model=SearchResponse)
@limiter.limit(settings.RATE_LIMIT_AI)
async def vector_search(
    request: Request,
    payload: SearchRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Vector search on the knowledge base."""
    results = await SearchService(db).vector_search(
        query=payload.query,
        top_k=payload.top_k,
        filters=payload.filters,
    )
    return SearchResponse(**results)


@router.post("/hybrid", response_model=SearchResponse)
@limiter.limit(settings.RATE_LIMIT_AI)
async def hybrid_search(
    request: Request,
    payload: HybridSearchRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Hybrid (vector + BM25) search on the knowledge base."""
    results = await SearchService(db).hybrid_search(
        query=payload.query,
        top_k=payload.top_k,
        vector_weight=payload.vector_weight,
        bm25_weight=payload.bm25_weight,
        filters=payload.filters,
    )
    return SearchResponse(**results)


@router.post("", response_model=SearchResponse)
@limiter.limit(settings.RATE_LIMIT_AI)
async def search(
    request: Request,
    payload: SearchRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Default search (vector) on the knowledge base."""
    results = await SearchService(db).vector_search(
        query=payload.query,
        top_k=payload.top_k,
        filters=payload.filters,
    )
    return SearchResponse(**results)


@router.get("/stats")
async def get_search_stats(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Knowledge base statistics."""
    return await SearchService(db).get_stats()
