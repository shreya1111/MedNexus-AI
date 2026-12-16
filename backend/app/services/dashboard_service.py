"""
Dashboard service for analytics and metrics.

All numbers come from the database or the vector store; nothing is estimated.
"""

import logging
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.clock import utcnow
from app.core.config import settings
from app.database.models import Conversation, Session as ChatSession, User
from app.database.session import check_db

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_PROCESS_STARTED = time.time()

_collection_manager: Optional[Any] = None
_collection_failed = False
_collection_lock = threading.Lock()


def _knowledge_base_size() -> int:
    """
    Number of chunks in the vector store (blocking; run in a worker thread).

    Uses a light-weight collection manager (no embedder), created once.
    Returns 0 if the vector stack is not installed or has no collection.
    """
    global _collection_manager, _collection_failed
    if _collection_failed:
        return 0

    with _collection_lock:
        if _collection_manager is None:
            try:
                if str(_PROJECT_ROOT) not in sys.path:
                    sys.path.append(str(_PROJECT_ROOT))
                from scripts.vector_db.collection_manager import CollectionManager
                from scripts.utils.config_loader import load_yaml_config

                config = load_yaml_config(_PROJECT_ROOT / "config" / "retrieval.yaml")
                _collection_manager = CollectionManager(config)
            except Exception:
                logger.warning("dashboard_vector_store_unavailable", exc_info=True)
                _collection_failed = True
                return 0

    try:
        return int(_collection_manager.get_or_create_collection().count())
    except Exception:
        logger.warning("dashboard_collection_count_failed", exc_info=True)
        return 0


class DashboardService:
    """Dashboard service for analytics."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_dashboard_stats(self, user_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Dashboard statistics.

        Args:
            user_id: restrict to one user; ``None`` aggregates every user.
        """
        now = utcnow()
        last_7_days = now - timedelta(days=7)

        def scoped(stmt, model):
            return stmt.where(model.user_id == user_id) if user_id is not None else stmt

        total_conversations = await self.db.scalar(
            scoped(select(func.count(ChatSession.id)), ChatSession)
        )
        total_messages = await self.db.scalar(
            scoped(select(func.count(Conversation.id)), Conversation)
        )
        recent_activity = await self.db.scalar(
            scoped(
                select(func.count(Conversation.id)).where(Conversation.created_at >= last_7_days),
                Conversation,
            )
        )
        avg_confidence = await self.db.scalar(
            scoped(
                select(func.avg(Conversation.confidence)).where(
                    Conversation.role == "assistant",
                    Conversation.confidence.isnot(None),
                ),
                Conversation,
            )
        )
        total_users = (
            await self.db.scalar(select(func.count(User.id))) if user_id is None else None
        )

        knowledge_base_size = await run_in_threadpool(_knowledge_base_size)

        return {
            "total_conversations": total_conversations or 0,
            "total_messages": total_messages or 0,
            "knowledge_base_size": knowledge_base_size,
            "avg_confidence": round(float(avg_confidence), 4) if avg_confidence else 0.0,
            "recent_activity_7d": recent_activity or 0,
            "total_users": total_users,
            "last_updated": now.isoformat(),
        }

    async def get_usage_trend(self, user_id: Optional[int] = None, days: int = 7) -> Dict[str, Any]:
        """Per-day conversation and message counts for the last ``days`` days."""
        today = utcnow().date()
        start = today - timedelta(days=days - 1)
        start_dt = datetime(start.year, start.month, start.day)

        def scoped(stmt, model):
            return stmt.where(model.user_id == user_id) if user_id is not None else stmt

        day_expr_msg = func.date(Conversation.created_at)
        msg_rows = await self.db.execute(
            scoped(
                select(day_expr_msg, func.count(Conversation.id))
                .where(Conversation.created_at >= start_dt)
                .group_by(day_expr_msg),
                Conversation,
            )
        )
        messages = {str(day): count for day, count in msg_rows.all()}

        day_expr_conv = func.date(ChatSession.created_at)
        conv_rows = await self.db.execute(
            scoped(
                select(day_expr_conv, func.count(ChatSession.id))
                .where(ChatSession.created_at >= start_dt)
                .group_by(day_expr_conv),
                ChatSession,
            )
        )
        conversations = {str(day): count for day, count in conv_rows.all()}

        data = []
        for i in range(days):
            day = (start + timedelta(days=i)).isoformat()
            data.append(
                {
                    "date": day,
                    "conversations": conversations.get(day, 0),
                    "messages": messages.get(day, 0),
                }
            )
        return {"days": days, "data": data}

    async def get_system_health(self) -> Dict[str, Any]:
        """Basic service health (database check is a real query)."""
        database_ok = await check_db()
        return {
            "status": "healthy" if database_ok else "unhealthy",
            "database": "connected" if database_ok else "unavailable",
            "vector_db": "available" if not _collection_failed else "unavailable",
            "ai_service": "configured" if settings.SAMBANOVA_API_KEY else "not_configured",
            "uptime_hours": round((time.time() - _PROCESS_STARTED) / 3600, 2),
            "last_check": utcnow().isoformat(),
        }
