"""
Authentication service.

Handles user authentication, registration, and token management.
"""

import logging
from datetime import timedelta
from typing import Optional, Tuple

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.config import settings
from app.core.exceptions import AuthenticationError, AuthorizationError, ConflictError
from app.core.email import send_email
from app.core.security import (
    PURPOSE_EMAIL_VERIFY,
    PURPOSE_PASSWORD_RESET,
    create_access_token,
    create_purpose_token,
    create_refresh_token,
    decode_purpose_token,
    decode_token,
    get_password_hash,
    password_fingerprint,
    verify_dummy_password,
    verify_password,
    verify_token_type,
)
from app.database.models import RefreshToken, User, UserRole
from app.schemas.user import UserCreate

logger = logging.getLogger(__name__)


def normalize_email(email: str) -> str:
    """Emails are case-insensitive; store and compare them lower-cased."""
    return email.strip().lower()


class AuthService:
    """Authentication service for user management."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def register_user(self, user_create: UserCreate) -> User:
        """
        Register a new user.

        Self-registered accounts are always patients and unverified. Role
        changes are an administrator action.

        Raises:
            AuthorizationError: if registration is disabled.
            ConflictError: if the email already exists.
        """
        if not settings.ENABLE_REGISTRATION:
            raise AuthorizationError("Registration is currently disabled")

        email = normalize_email(user_create.email)

        existing = await self.get_user_by_email(email)
        if existing:
            raise ConflictError("Email already registered")

        user = User(
            email=email,
            full_name=user_create.full_name,
            role=UserRole.PATIENT,
            hashed_password=get_password_hash(user_create.password),
            is_active=True,
            is_verified=False,
            is_superuser=False,
        )
        self.db.add(user)
        try:
            await self.db.commit()
        except IntegrityError:
            # Lost a race with a concurrent registration of the same email.
            await self.db.rollback()
            raise ConflictError("Email already registered")
        await self.db.refresh(user)

        logger.info("user_registered", extra={"user_id": user.id})
        await self.send_verification_email(user)  # best effort, never raises
        return user

    async def authenticate_user(
        self,
        email: str,
        password: str,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> Tuple[User, str, str]:
        """
        Authenticate a user and issue tokens.

        Raises:
            AuthenticationError: with one generic message for every failure
                cause, so responses do not reveal which accounts exist.
        """
        user = await self.get_user_by_email(email)

        if not user:
            verify_dummy_password(password)  # equalise timing
            raise AuthenticationError("Invalid email or password")

        if not verify_password(password, user.hashed_password):
            raise AuthenticationError("Invalid email or password")

        if not user.is_active:
            raise AuthenticationError("Invalid email or password")

        user.last_login = utcnow()

        access_token = create_access_token(data={"sub": user.id})
        refresh_token_str = create_refresh_token(data={"sub": user.id})
        self._store_refresh_token(user.id, refresh_token_str, user_agent, ip_address)
        await self.db.commit()

        return user, access_token, refresh_token_str

    async def refresh_access_token(
        self,
        refresh_token: str,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> Tuple[str, str]:
        """
        Rotate a refresh token.

        Each refresh token is single-use. Presenting one that was already
        rotated indicates it was stolen or replayed, so every session of that
        user is revoked.
        """
        payload = decode_token(refresh_token)
        if not payload:
            raise AuthenticationError("Invalid or expired refresh token")

        if not verify_token_type(payload, "refresh"):
            raise AuthenticationError("Invalid token type")

        sub = payload.get("sub")
        try:
            user_id = int(sub)
        except (TypeError, ValueError):
            raise AuthenticationError("Invalid token payload")

        result = await self.db.execute(
            select(RefreshToken).where(
                RefreshToken.token == refresh_token,
                RefreshToken.user_id == user_id,
            )
        )
        stored = result.scalar_one_or_none()

        if stored is None:
            raise AuthenticationError("Refresh token not found")

        if stored.is_revoked:
            logger.warning("refresh_token_reuse_detected", extra={"user_id": user_id})
            await self.revoke_all_user_tokens(user_id)
            await self.db.commit()
            raise AuthenticationError("Refresh token has been revoked")

        if stored.expires_at < utcnow():
            raise AuthenticationError("Refresh token expired")

        user = await self.get_user_by_id(user_id)
        if not user or not user.is_active:
            raise AuthenticationError("User not found or inactive")

        stored.is_revoked = True
        stored.revoked_at = utcnow()

        new_access = create_access_token(data={"sub": user.id})
        new_refresh = create_refresh_token(data={"sub": user.id})
        self._store_refresh_token(user.id, new_refresh, user_agent, ip_address)
        await self.db.commit()

        return new_access, new_refresh

    async def logout_user(self, refresh_token: str, user_id: int) -> None:
        """
        Revoke a refresh token, only if it belongs to ``user_id``.

        Unknown, already-revoked or foreign tokens are silently ignored so the
        endpoint is idempotent and does not leak token validity.
        """
        result = await self.db.execute(
            select(RefreshToken).where(
                RefreshToken.token == refresh_token,
                RefreshToken.user_id == user_id,
                RefreshToken.is_revoked == False,  # noqa: E712
            )
        )
        stored = result.scalar_one_or_none()
        if stored:
            stored.is_revoked = True
            stored.revoked_at = utcnow()
            await self.db.commit()

    async def revoke_all_user_tokens(self, user_id: int) -> None:
        """Revoke every active refresh token of a user (caller commits)."""
        await self.db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.is_revoked == False)  # noqa: E712
            .values(is_revoked=True, revoked_at=utcnow())
        )

    # ------------------------------------------------------------------ #
    # Password reset
    # ------------------------------------------------------------------ #
    async def request_password_reset(self, email: str) -> None:
        """
        Email a reset link if the account exists and is active.

        Returns nothing and never raises for an unknown address, so the
        endpoint cannot be used to discover which emails are registered.
        """
        user = await self.get_user_by_email(email)
        if not user or not user.is_active:
            return

        token = create_purpose_token(
            PURPOSE_PASSWORD_RESET,
            user.id,
            timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
            pf=password_fingerprint(user.hashed_password),
        )
        link = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?token={token}"
        await send_email(
            user.email,
            "Reset your MedNexus password",
            "Hello,\n\n"
            "We received a request to reset your MedNexus password. Use the link below "
            f"within {settings.PASSWORD_RESET_EXPIRE_MINUTES} minutes:\n\n{link}\n\n"
            "If you did not request this, you can ignore this email; your password will "
            "not change.\n",
        )

    async def reset_password(self, token: str, new_password: str) -> None:
        """
        Set a new password from a reset link and sign the user out everywhere.

        Raises:
            AuthenticationError: if the link is invalid, expired or already used.
        """
        payload = decode_purpose_token(token, PURPOSE_PASSWORD_RESET)
        invalid = AuthenticationError("This password reset link is invalid or has expired")
        if not payload:
            raise invalid

        try:
            user = await self.get_user_by_id(int(payload.get("sub")))
        except (TypeError, ValueError):
            raise invalid
        if not user or not user.is_active:
            raise invalid

        # The link is bound to the password it was issued for, so it works once.
        if payload.get("pf") != password_fingerprint(user.hashed_password):
            raise invalid

        user.hashed_password = get_password_hash(new_password)
        await self.revoke_all_user_tokens(user.id)
        await self.db.commit()
        logger.info("password_reset_completed", extra={"user_id": user.id})

    # ------------------------------------------------------------------ #
    # Email verification
    # ------------------------------------------------------------------ #
    async def send_verification_email(self, user: User) -> bool:
        """Email a verification link. Returns False if already verified."""
        if user.is_verified:
            return False

        token = create_purpose_token(
            PURPOSE_EMAIL_VERIFY,
            user.id,
            timedelta(hours=settings.EMAIL_VERIFY_EXPIRE_HOURS),
            email=user.email,
        )
        link = f"{settings.FRONTEND_URL.rstrip('/')}/verify-email?token={token}"
        await send_email(
            user.email,
            "Verify your MedNexus email address",
            "Welcome to MedNexus.\n\n"
            f"Confirm your email address within {settings.EMAIL_VERIFY_EXPIRE_HOURS} hours:\n\n"
            f"{link}\n",
        )
        return True

    async def verify_email(self, token: str) -> User:
        """
        Mark the address in a verification link as verified.

        Raises:
            AuthenticationError: if the link is invalid/expired, or the account's
                email changed after the link was issued.
        """
        payload = decode_purpose_token(token, PURPOSE_EMAIL_VERIFY)
        invalid = AuthenticationError("This verification link is invalid or has expired")
        if not payload:
            raise invalid

        try:
            user = await self.get_user_by_id(int(payload.get("sub")))
        except (TypeError, ValueError):
            raise invalid
        if not user or not user.is_active or payload.get("email") != user.email:
            raise invalid

        if not user.is_verified:
            user.is_verified = True
            await self.db.commit()
        return user

    async def get_user_by_id(self, user_id: int) -> Optional[User]:
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def get_user_by_email(self, email: str) -> Optional[User]:
        """Case-insensitive lookup (also matches legacy mixed-case rows)."""
        result = await self.db.execute(
            select(User).where(func.lower(User.email) == normalize_email(email))
        )
        return result.scalar_one_or_none()

    def _store_refresh_token(
        self,
        user_id: int,
        token: str,
        user_agent: Optional[str],
        ip_address: Optional[str],
    ) -> None:
        self.db.add(
            RefreshToken(
                user_id=user_id,
                token=token,
                expires_at=utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
                user_agent=(user_agent or None) and user_agent[:512],
                ip_address=(ip_address or None) and ip_address[:45],
            )
        )
