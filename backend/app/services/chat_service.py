"""
Chat service.

Integrates with the Medical AI Assistant (RAG + conversation engine). The
assistant owns a Chroma collection, an embedder and an LLM client, so one
instance is created per process and shared between requests. Its blocking
calls run in a worker thread.
"""

import logging
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.clock import utcnow
from app.core.exceptions import (
    ExternalServiceError,
    MedNexusException,
    NotFoundError,
    ServiceError,
)
from app.database.models import Conversation, Session, User

logger = logging.getLogger(__name__)

# Repo root: backend/app/services/chat_service.py -> parents[3]
_PROJECT_ROOT = Path(__file__).resolve().parents[3]

_assistant = None
_assistant_lock = threading.Lock()


def _load_assistant_class():
    """
    Lazily import the Medical Assistant.

    Imported on demand so the heavy AI/vector dependencies (chromadb,
    sentence-transformers, httpx, ...) are not needed just to start the API.

    Raises ExternalServiceError (503) if the optional AI stack is missing.
    """
    scripts_dir = str(_PROJECT_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.append(scripts_dir)
    try:
        from ai.assistant import MedicalAssistant
    except ImportError as e:
        logger.error("assistant_import_failed: %s", e)
        raise ExternalServiceError(
            "Chat service is unavailable: required AI dependencies are not installed"
        )
    return MedicalAssistant


def get_assistant():
    """Return the process-wide MedicalAssistant, creating it on first use."""
    global _assistant
    if _assistant is not None:
        return _assistant

    with _assistant_lock:
        if _assistant is not None:
            return _assistant
        try:
            MedicalAssistant = _load_assistant_class()
            config_dir = _PROJECT_ROOT / "config"
            _assistant = MedicalAssistant(
                config_path=str(config_dir / "assistant.yaml"),
                retrieval_config_path=str(config_dir / "retrieval.yaml"),
                embedding_config_path=str(config_dir / "embedding.yaml"),
            )
        except ExternalServiceError:
            raise
        except Exception:
            logger.exception("assistant_init_failed")
            raise ExternalServiceError(
                "Chat service is unavailable: failed to initialize the medical assistant"
            )
    return _assistant


def reset_assistant() -> None:
    """Drop the cached assistant (used by tests)."""
    global _assistant
    with _assistant_lock:
        _assistant = None


class ChatService:
    """Chat service for medical AI conversations."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def send_message(
        self,
        user: User,
        message: str,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send a message and return the assistant's answer."""
        try:
            assistant = await run_in_threadpool(get_assistant)

            if session_id:
                session = await self._get_session(user.id, session_id)
                if not session:
                    raise NotFoundError("Session not found")
            else:
                session = await self._create_session(user.id, assistant)
                session_id = session.session_id

            history = await self._get_conversation_history(session.id)

            # The assistant makes blocking network calls (embedding + LLM).
            response = await run_in_threadpool(
                assistant.ask,
                query=message,
                conversation_history=history,
                session_id=session_id,
            )

            token_usage = response.token_usage or {}
            tokens_used = token_usage.get("total", 0)

            await self._save_message(
                user_id=user.id, session_id=session.id, role="user", content=message
            )
            await self._save_message(
                user_id=user.id,
                session_id=session.id,
                role="assistant",
                content=response.answer,
                metadata={
                    "confidence": response.confidence,
                    "latency_ms": response.latency_ms,
                    "citations": [
                        c.__dict__ if hasattr(c, "__dict__") else c
                        for c in response.citations
                    ],
                    "followup_questions": response.followup_questions,
                },
                tokens_used=tokens_used,
                latency_ms=response.latency_ms,
                confidence=response.confidence,
            )

            session.message_count += 2
            session.last_accessed = utcnow()
            await self.db.commit()

            return {
                "message": response.answer,
                "session_id": session_id,
                "confidence": response.confidence,
                "followup_questions": response.followup_questions or [],
                "citations": [
                    {
                        "source": c.source if hasattr(c, "source") else str(c),
                        "similarity": c.similarity if hasattr(c, "similarity") else 0.0,
                    }
                    for c in response.citations
                ],
                "metadata": {
                    "latency_ms": response.latency_ms,
                    "tokens_used": tokens_used,
                    "safety_check": getattr(response.safety_check, "category", "safe"),
                },
                "latency_ms": response.latency_ms,
            }

        except MedNexusException:
            raise  # handled errors (404, 503, ...) propagate unchanged
        except Exception:
            # Log the cause; never echo internal error text to the client.
            logger.exception("chat_request_failed", extra={"user_id": user.id})
            raise ServiceError("The assistant could not process your request. Please try again.")

    async def get_chat_history(
        self,
        user: User,
        session_id: str,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Messages of one of the user's sessions, oldest first."""
        session = await self._get_session(user.id, session_id)
        if not session:
            raise NotFoundError("Session not found")

        query = (
            select(Conversation)
            .where(Conversation.session_id == session.id)
            .order_by(Conversation.created_at.asc(), Conversation.id.asc())
        )
        if limit:
            query = query.limit(limit)

        messages = (await self.db.execute(query)).scalars().all()
        return [
            {
                "role": msg.role,
                "content": msg.content,
                "timestamp": msg.created_at,
                "metadata": msg.extra_data,
            }
            for msg in messages
        ]

    @staticmethod
    def _session_dict(session: Session) -> Dict[str, Any]:
        return {
            "session_id": session.session_id,
            "message_count": session.message_count,
            "created_at": session.created_at,
            "last_accessed": session.last_accessed,
            "is_active": session.is_active,
            "metadata": session.data,
        }

    async def get_user_sessions(self, user: User) -> List[Dict[str, Any]]:
        """All active sessions of a user, most recent first."""
        result = await self.db.execute(
            select(Session)
            .where(Session.user_id == user.id, Session.is_active == True)  # noqa: E712
            .order_by(Session.last_accessed.desc())
        )
        return [self._session_dict(s) for s in result.scalars().all()]

    async def get_session_info(self, user: User, session_id: str) -> Dict[str, Any]:
        """One session of the user, or NotFoundError."""
        session = await self._get_session(user.id, session_id)
        if not session:
            raise NotFoundError("Session not found")
        return self._session_dict(session)

    async def clear_chat_history(self, user: User, session_id: str) -> None:
        """Delete all messages of a session and reset the assistant's memory."""
        session = await self._get_session(user.id, session_id)
        if not session:
            raise NotFoundError("Session not found")

        await self.db.execute(
            delete(Conversation).where(Conversation.session_id == session.id)
        )
        session.message_count = 0
        await self.db.commit()

        if _assistant is not None:
            try:
                await run_in_threadpool(_assistant.clear_conversation, session_id)
            except Exception:
                logger.warning("assistant_clear_failed", exc_info=True)

    async def _create_session(self, user_id: int, assistant) -> Session:
        session_id = await run_in_threadpool(assistant.start_conversation)
        session = Session(
            user_id=user_id,
            session_id=session_id,
            message_count=0,
            is_active=True,
        )
        self.db.add(session)
        await self.db.commit()
        await self.db.refresh(session)
        return session

    async def _get_session(self, user_id: int, session_id: str) -> Optional[Session]:
        """Fetch a session only if it belongs to ``user_id``."""
        result = await self.db.execute(
            select(Session).where(
                Session.user_id == user_id,
                Session.session_id == session_id,
                Session.is_active == True,  # noqa: E712
            )
        )
        return result.scalar_one_or_none()

    async def _save_message(
        self,
        user_id: int,
        session_id: int,
        role: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
        tokens_used: Optional[int] = None,
        latency_ms: Optional[float] = None,
        confidence: Optional[float] = None,
    ) -> Conversation:
        message = Conversation(
            user_id=user_id,
            session_id=session_id,
            role=role,
            content=content,
            extra_data=metadata,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
            confidence=confidence,
        )
        self.db.add(message)
        await self.db.commit()
        await self.db.refresh(message)
        return message

    async def _get_conversation_history(
        self,
        session_id: int,
        limit: int = 10,
    ) -> List[Dict[str, str]]:
        """Recent messages in the format the assistant expects, oldest first."""
        result = await self.db.execute(
            select(Conversation)
            .where(Conversation.session_id == session_id)
            .order_by(Conversation.created_at.desc(), Conversation.id.desc())
            .limit(limit)
        )
        messages = list(reversed(result.scalars().all()))
        return [{"role": m.role, "content": m.content} for m in messages]
