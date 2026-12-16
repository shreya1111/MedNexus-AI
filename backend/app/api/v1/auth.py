"""
Authentication API endpoints.

Handles user registration, login, logout, and token refresh.
"""

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.limiter import limiter
from app.database.session import get_db
from app.schemas.user import (
    User,
    UserCreate,
    Token,
    LoginRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    RefreshTokenRequest,
    VerifyEmailRequest,
)
from app.services.auth_service import AuthService
from app.dependencies.auth import get_current_user
from app.database.models import User as UserModel


router = APIRouter(prefix="/auth", tags=["Authentication"])


def _client_info(request: Request):
    ip = request.client.host if request.client else None
    return request.headers.get("user-agent"), ip


@router.post("/register", response_model=User, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_REGISTER)
async def register(
    request: Request,
    user_create: UserCreate,
    db: AsyncSession = Depends(get_db),
):
    """Register a new patient account."""
    return await AuthService(db).register_user(user_create)


@router.post("/login", response_model=Token)
@limiter.limit(settings.RATE_LIMIT_LOGIN)
async def login(
    request: Request,
    login_request: LoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """Log in and receive an access/refresh token pair."""
    user_agent, ip = _client_info(request)
    _, access_token, refresh_token = await AuthService(db).authenticate_user(
        email=login_request.email,
        password=login_request.password,
        user_agent=user_agent,
        ip_address=ip,
    )
    return Token(access_token=access_token, refresh_token=refresh_token, token_type="bearer")


@router.post("/refresh", response_model=Token)
@limiter.limit(settings.RATE_LIMIT_REFRESH)
async def refresh_token(
    request: Request,
    refresh_request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db),
):
    """Exchange a refresh token for a new pair (the old one is revoked)."""
    user_agent, ip = _client_info(request)
    access_token, new_refresh = await AuthService(db).refresh_access_token(
        refresh_request.refresh_token, user_agent=user_agent, ip_address=ip
    )
    return Token(access_token=access_token, refresh_token=new_refresh, token_type="bearer")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    refresh_request: RefreshTokenRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke the caller's refresh token."""
    await AuthService(db).logout_user(refresh_request.refresh_token, current_user.id)


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(settings.RATE_LIMIT_REGISTER)
async def forgot_password(
    request: Request,
    payload: PasswordResetRequest,
    db: AsyncSession = Depends(get_db),
):
    """Email a password-reset link. Always answers the same way, so it cannot be
    used to find out which addresses are registered."""
    await AuthService(db).request_password_reset(payload.email)
    return {"message": "If an account exists for that email, a reset link has been sent."}


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(settings.RATE_LIMIT_LOGIN)
async def reset_password(
    request: Request,
    payload: PasswordResetConfirm,
    db: AsyncSession = Depends(get_db),
):
    """Set a new password using a reset link. All sessions are signed out."""
    await AuthService(db).reset_password(payload.token, payload.new_password)


@router.post("/verify-email")
@limiter.limit(settings.RATE_LIMIT_LOGIN)
async def verify_email(
    request: Request,
    payload: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db),
):
    """Confirm an email address using the link that was emailed."""
    await AuthService(db).verify_email(payload.token)
    return {"message": "Email verified"}


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(settings.RATE_LIMIT_REGISTER)
async def resend_verification(
    request: Request,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Send the signed-in user a new verification email."""
    sent = await AuthService(db).send_verification_email(current_user)
    return {"message": "Verification email sent" if sent else "Email is already verified"}


@router.get("/me", response_model=User)
async def get_current_user_info(current_user: UserModel = Depends(get_current_user)):
    """Return the authenticated user."""
    return current_user
