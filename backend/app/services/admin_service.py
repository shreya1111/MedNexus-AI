"""
Admin service for system administration.

Every public method requires a superuser (``_check_admin``).
"""

import logging
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import psutil
from sqlalchemy import and_, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.clock import utcnow
from app.core.config import settings
from app.core.exceptions import AuthorizationError, NotFoundError, ValidationError
from app.database.models import (
    APIUsage,
    Conversation,
    Document,
    MedicalReport,
    Session as ChatSession,
    User,
    UserRole,
)
from app.database.session import check_db
from app.services.auth_service import AuthService
from app.services.upload_utils import safe_unlink

logger = logging.getLogger(__name__)


def _parse_role(value: str) -> UserRole:
    """Convert a role string to ``UserRole`` or raise a 422."""
    try:
        return UserRole(value.lower())
    except ValueError:
        valid = ", ".join(r.value for r in UserRole)
        raise ValidationError(f"Invalid role '{value}'. Valid roles: {valid}")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class AdminService:
    """Admin service for system management."""

    def __init__(self, db: AsyncSession):
        self.db = db

    def _check_admin(self, user: User) -> None:
        if not user.is_superuser:
            raise AuthorizationError("Admin access required")

    async def _get_user_or_404(self, user_id: int) -> User:
        result = await self.db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise NotFoundError("User not found")
        return user

    async def _count(self, model, user_id: int) -> int:
        result = await self.db.execute(
            select(func.count(model.id)).where(model.user_id == user_id)
        )
        return result.scalar_one()

    # ------------------------------------------------------------------ #
    # Users
    # ------------------------------------------------------------------ #
    async def get_users(
        self,
        admin_user: User,
        page: int = 1,
        page_size: int = 20,
        role: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Paginated user list."""
        self._check_admin(admin_user)

        filters = []
        if role:
            filters.append(User.role == _parse_role(role))
        if is_active is not None:
            filters.append(User.is_active == is_active)

        query = select(User)
        count_query = select(func.count(User.id))
        if filters:
            query = query.where(and_(*filters))
            count_query = count_query.where(and_(*filters))

        total = (await self.db.execute(count_query)).scalar_one()

        query = (
            query.order_by(desc(User.created_at), desc(User.id))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        users = (await self.db.execute(query)).scalars().all()

        return [
            {
                "id": u.id,
                "email": u.email,
                "full_name": u.full_name,
                "role": u.role.value,
                "is_active": u.is_active,
                "is_verified": u.is_verified,
                "last_login": u.last_login,
                "created_at": u.created_at,
            }
            for u in users
        ], total

    async def get_user(self, admin_user: User, user_id: int) -> Dict[str, Any]:
        """Detailed information about one user."""
        self._check_admin(admin_user)
        user = await self._get_user_or_404(user_id)

        return {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role.value,
            "is_active": user.is_active,
            "is_verified": user.is_verified,
            "is_superuser": user.is_superuser,
            "last_login": user.last_login,
            "created_at": user.created_at,
            "updated_at": user.updated_at,
            "statistics": {
                "total_conversations": await self._count(ChatSession, user.id),
                "total_messages": await self._count(Conversation, user.id),
                "total_documents": await self._count(Document, user.id),
                "total_reports": await self._count(MedicalReport, user.id),
            },
        }

    async def update_user(
        self,
        admin_user: User,
        user_id: int,
        full_name: Optional[str] = None,
        role: Optional[str] = None,
        is_active: Optional[bool] = None,
        is_verified: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Update a user's name, role, or status."""
        self._check_admin(admin_user)
        user = await self._get_user_or_404(user_id)

        new_role = _parse_role(role) if role else None

        if is_active is False:
            if user.id == admin_user.id:
                raise ValidationError("Cannot deactivate your own account")
            if user.is_superuser:
                raise ValidationError("Superuser accounts cannot be deactivated from the API")

        if full_name and full_name.strip():
            user.full_name = full_name.strip()
        if new_role is not None:
            user.role = new_role
        if is_verified is not None:
            user.is_verified = is_verified
        if is_active is not None:
            user.is_active = is_active
            if not is_active:
                # Sign the user out everywhere.
                await AuthService(self.db).revoke_all_user_tokens(user.id)

        await self.db.commit()
        logger.info(
            "admin_user_updated",
            extra={"admin_id": admin_user.id, "target_id": user.id},
        )
        return await self.get_user(admin_user, user_id)

    async def delete_user(self, admin_user: User, user_id: int) -> None:
        """Delete a user together with their data and stored files."""
        self._check_admin(admin_user)

        if user_id == admin_user.id:
            raise ValidationError("Cannot delete your own account")

        user = await self._get_user_or_404(user_id)
        if user.is_superuser:
            raise ValidationError("Superuser accounts cannot be deleted from the API")

        docs = (
            await self.db.execute(select(Document).where(Document.user_id == user.id))
        ).scalars().all()
        paths: List[Optional[str]] = []
        for doc in docs:
            extra = doc.extra_data or {}
            paths += [doc.file_path, extra.get("output_path"), extra.get("metadata_path")]

        await self.db.delete(user)
        await self.db.commit()

        # Files are removed only after the database change succeeded.
        upload_root = Path(settings.UPLOAD_DIR).resolve()
        for p in paths:
            safe_unlink(p, upload_root)

        logger.info(
            "admin_user_deleted",
            extra={"admin_id": admin_user.id, "target_id": user_id},
        )

    # ------------------------------------------------------------------ #
    # System
    # ------------------------------------------------------------------ #
    async def get_system_stats(self, admin_user: User) -> Dict[str, Any]:
        """System-wide statistics."""
        self._check_admin(admin_user)

        async def scalar(stmt):
            return (await self.db.execute(stmt)).scalar_one()

        thirty_days_ago = utcnow() - timedelta(days=30)

        return {
            "total_users": await scalar(select(func.count(User.id))),
            "active_users": await scalar(
                select(func.count(User.id)).where(User.last_login >= thirty_days_ago)
            ),
            "total_conversations": await scalar(select(func.count(ChatSession.id))),
            "total_messages": await scalar(select(func.count(Conversation.id))),
            "total_documents": await scalar(select(func.count(Document.id))),
            "total_reports": await scalar(select(func.count(MedicalReport.id))),
            "total_searches": await scalar(
                select(func.count(APIUsage.id)).where(APIUsage.endpoint.like("%/search%"))
            ),
            "avg_confidence": float(
                await scalar(
                    select(func.avg(Conversation.confidence)).where(
                        Conversation.confidence.isnot(None)
                    )
                )
                or 0.0
            ),
            "avg_latency_ms": float(
                await scalar(
                    select(func.avg(Conversation.latency_ms)).where(
                        Conversation.latency_ms.isnot(None)
                    )
                )
                or 0.0
            ),
        }

    @staticmethod
    def _resources() -> Dict[str, float]:
        """Host resource usage (blocking, so run in a worker thread)."""
        return {
            "cpu": psutil.cpu_percent(interval=0.2),
            "memory": psutil.virtual_memory().percent,
            "disk": psutil.disk_usage(Path.cwd().anchor or "/").percent,
        }

    async def get_system_health(self, admin_user: User) -> Dict[str, Any]:
        """
        System health.

        The database status is a real query. The vector DB and AI provider
        report what is known without calling the external provider on every
        request.
        """
        self._check_admin(admin_user)

        database_ok = await check_db()

        from app.services import search_service  # local import: avoids a cycle at startup

        vector_db = "healthy" if search_service._stack is not None else "not_initialized"
        ai_service = "configured" if settings.SAMBANOVA_API_KEY else "not_configured"

        res = await run_in_threadpool(self._resources)

        if not database_ok:
            overall = "unhealthy"
        elif res["cpu"] > 80 or res["memory"] > 80 or res["disk"] > 90:
            overall = "degraded"
        else:
            overall = "healthy"

        return {
            "status": overall,
            "database": "healthy" if database_ok else "unhealthy",
            "vector_db": vector_db,
            "ai_service": ai_service,
            "cpu_usage": res["cpu"],
            "memory_usage": res["memory"],
            "disk_usage": res["disk"],
        }

    async def get_activity_logs(
        self,
        admin_user: User,
        page: int = 1,
        page_size: int = 50,
        user_id: Optional[int] = None,
        endpoint: Optional[str] = None,
        status_code: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Paginated API usage log."""
        self._check_admin(admin_user)

        filters = []
        if user_id:
            filters.append(APIUsage.user_id == user_id)
        if endpoint:
            filters.append(APIUsage.endpoint.like(f"%{_escape_like(endpoint)}%", escape="\\"))
        if status_code:
            filters.append(APIUsage.status_code == status_code)

        query = select(APIUsage, User.email).join(User, APIUsage.user_id == User.id)
        count_query = select(func.count(APIUsage.id))
        if filters:
            query = query.where(and_(*filters))
            count_query = count_query.where(and_(*filters))

        total = (await self.db.execute(count_query)).scalar_one()

        query = (
            query.order_by(desc(APIUsage.request_time), desc(APIUsage.id))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self.db.execute(query)).all()

        return [
            {
                "id": row.APIUsage.id,
                "user_id": row.APIUsage.user_id,
                "user_email": row.email,
                "action": row.APIUsage.method,
                "endpoint": row.APIUsage.endpoint,
                "status_code": row.APIUsage.status_code,
                "timestamp": row.APIUsage.request_time,
                "latency_ms": row.APIUsage.response_time_ms,
            }
            for row in rows
        ], total
