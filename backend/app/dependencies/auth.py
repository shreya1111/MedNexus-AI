"""
Authentication dependencies.

Provides dependency injection for authentication and authorization.
"""

from typing import Optional
from fastapi import Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database.session import get_db
from app.database.models import User, UserRole
from app.core.security import decode_token, verify_token_type
from app.core.exceptions import AuthenticationError, AuthorizationError


# auto_error=False so a missing/invalid Authorization header yields a proper
# 401 (FastAPI's default is 403, which breaks token-refresh handling in clients).
security = HTTPBearer(auto_error=False)


async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Get the current authenticated user from the bearer token.

    Raises:
        AuthenticationError: if the token is missing, invalid, of the wrong
            type, or the user does not exist / is inactive.
    """
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Not authenticated")

    payload = decode_token(credentials.credentials)
    if not payload:
        raise AuthenticationError("Invalid or expired token")

    if not verify_token_type(payload, "access"):
        raise AuthenticationError("Invalid token type")

    # "sub" is stored as a string per the JWT spec
    sub = payload.get("sub")
    if sub is None:
        raise AuthenticationError("Invalid token payload")
    try:
        user_id = int(sub)
    except (TypeError, ValueError):
        raise AuthenticationError("Invalid token payload")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise AuthenticationError("User not found")

    if not user.is_active:
        raise AuthenticationError("User account is inactive")

    # Picked up by the request-context middleware for usage logging.
    request.state.user_id = user.id

    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Current user, guaranteed active (kept for readability at call sites)."""
    if not current_user.is_active:
        raise AuthenticationError("User account is inactive")
    return current_user


async def get_current_verified_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Current user, required to have a verified email address."""
    if not current_user.is_verified:
        raise AuthorizationError("User email is not verified")
    return current_user


async def get_current_superuser(
    current_user: User = Depends(get_current_user),
) -> User:
    """Current user, required to be a superuser."""
    if not current_user.is_superuser:
        raise AuthorizationError("Superuser privileges required")
    return current_user


def require_role(*allowed_roles: UserRole):
    """
    Dependency factory for role-based access control.

    Superusers always pass.
    """
    async def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles and not current_user.is_superuser:
            raise AuthorizationError(
                "Your role is not permitted to perform this action"
            )
        return current_user

    return role_checker


# Common role dependencies
require_patient = require_role(UserRole.PATIENT)
require_doctor = require_role(UserRole.DOCTOR)
require_researcher = require_role(UserRole.RESEARCHER)
require_admin = require_role(UserRole.ADMINISTRATOR)
