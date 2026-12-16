"""
Chat API endpoints.

Handles conversational AI interactions with the Medical AI Assistant.
"""

from typing import Optional
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.limiter import limiter
from app.database.session import get_db
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    ChatHistory,
    ChatHistoryList,
)
from app.services.chat_service import ChatService
from app.dependencies.auth import get_current_active_user
from app.database.models import User


router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", response_model=ChatResponse)
@limiter.limit(settings.RATE_LIMIT_AI)
async def send_message(
    request: Request,
    payload: ChatRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Send a message to the AI assistant and get a response."""
    service = ChatService(db)
    response = await service.send_message(
        user=current_user,
        message=payload.message,
        session_id=payload.session_id,
    )
    return ChatResponse(**response)


@router.get("/history", response_model=ChatHistoryList)
async def get_chat_sessions(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """List the current user's chat sessions."""
    sessions = await ChatService(db).get_user_sessions(current_user)
    return ChatHistoryList(sessions=sessions, total=len(sessions))


@router.get("/history/{session_id}", response_model=ChatHistory)
async def get_session_history(
    session_id: str,
    limit: Optional[int] = Query(None, ge=1, le=100),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Get the message history of one of the user's sessions."""
    service = ChatService(db)
    messages = await service.get_chat_history(
        user=current_user,
        session_id=session_id,
        limit=limit,
    )
    session_info = await service.get_session_info(current_user, session_id)

    return ChatHistory(
        session_id=session_id,
        messages=messages,
        total_messages=len(messages),
        created_at=session_info["created_at"],
        last_accessed=session_info["last_accessed"],
    )


@router.delete("/history/{session_id}", status_code=204)
async def clear_session_history(
    session_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Clear the message history of one of the user's sessions."""
    await ChatService(db).clear_chat_history(user=current_user, session_id=session_id)
