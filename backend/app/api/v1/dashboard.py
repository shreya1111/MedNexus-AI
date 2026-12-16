"""
Dashboard API endpoints.

Handles analytics and metrics requests.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db
from app.services.dashboard_service import DashboardService
from app.dependencies.auth import get_current_active_user, get_current_superuser
from app.database.models import User


router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/stats")
async def get_dashboard_stats(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Dashboard statistics for the current user."""
    return await DashboardService(db).get_dashboard_stats(user_id=current_user.id)


@router.get("/stats/all")
async def get_all_dashboard_stats(
    current_user: User = Depends(get_current_superuser),
    db: AsyncSession = Depends(get_db),
):
    """Dashboard statistics across all users (admin only)."""
    return await DashboardService(db).get_dashboard_stats(user_id=None)


@router.get("/trend")
async def get_usage_trend(
    days: int = Query(7, ge=1, le=90),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Per-day usage for the current user."""
    return await DashboardService(db).get_usage_trend(user_id=current_user.id, days=days)


@router.get("/health")
async def get_system_health(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Basic service health."""
    return await DashboardService(db).get_system_health()
