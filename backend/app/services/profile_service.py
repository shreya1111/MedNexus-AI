"""
Profile service for user profile and settings management.
"""

from typing import Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select

from app.core.clock import utcnow
from app.core.exceptions import ConflictError, ValidationError
from app.core.security import get_password_hash, verify_password
from app.database.models import (
    Conversation,
    Document,
    MedicalReport,
    Session as ChatSession,
    User,
    UserSettings,
)
from app.services.auth_service import AuthService, normalize_email


class ProfileService:
    """Profile service for user management."""

    # Default settings
    DEFAULT_SETTINGS = {
        "theme": "system",
        "language": "en",
        "notifications_enabled": True,
        "email_notifications": True,
        "ai_model": "Meta-Llama-3.3-70B-Instruct",
        "retrieval_top_k": 5,
        "chunk_size": 512,
        "embedding_provider": "sambanova",
    }

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _count(self, model, user_id: int) -> int:
        result = await self.db.execute(
            select(func.count(model.id)).where(model.user_id == user_id)
        )
        return result.scalar_one()

    async def get_profile(self, user: User) -> Dict[str, Any]:
        """Get user profile with statistics."""
        total_messages = await self._count(Conversation, user.id)
        total_conversations = await self._count(ChatSession, user.id)
        total_documents = await self._count(Document, user.id)
        total_reports = await self._count(MedicalReport, user.id)

        member_since = user.created_at.strftime("%B %Y")
        days_active = (utcnow() - user.created_at).days

        return {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role.value,
            "is_active": user.is_active,
            "is_verified": user.is_verified,
            "created_at": user.created_at,
            "updated_at": user.updated_at,
            "last_login": user.last_login,
            "statistics": {
                "total_conversations": total_conversations,
                "total_messages": total_messages,
                "total_documents": total_documents,
                "total_reports": total_reports,
                "member_since": member_since,
                "days_active": days_active,
            },
        }

    async def update_profile(
        self,
        user: User,
        full_name: Optional[str] = None,
        email: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update name and/or email. Changing the email requires re-verification."""
        email_changed = False
        if full_name and full_name.strip():
            user.full_name = full_name.strip()

        if email:
            new_email = normalize_email(email)
            if new_email != user.email.lower():
                existing = await AuthService(self.db).get_user_by_email(new_email)
                if existing and existing.id != user.id:
                    raise ConflictError("Email already in use")
                user.email = new_email
                user.is_verified = False
                email_changed = True

        await self.db.commit()
        await self.db.refresh(user)
        if email_changed:
            await AuthService(self.db).send_verification_email(user)
        return await self.get_profile(user)

    async def change_password(
        self,
        user: User,
        current_password: str,
        new_password: str,
    ) -> None:
        """
        Change the password and sign out every other session.

        Revoking refresh tokens means a stolen session cannot outlive a
        password change (access tokens expire on their own).
        """
        if not verify_password(current_password, user.hashed_password):
            raise ValidationError("Current password is incorrect")

        if verify_password(new_password, user.hashed_password):
            raise ValidationError("New password must be different from the current password")

        user.hashed_password = get_password_hash(new_password)
        await AuthService(self.db).revoke_all_user_tokens(user.id)
        await self.db.commit()

    async def _get_settings_row(self, user: User) -> Optional[UserSettings]:
        result = await self.db.execute(
            select(UserSettings).where(UserSettings.user_id == user.id)
        )
        return result.scalar_one_or_none()

    async def get_settings(self, user: User) -> Dict[str, Any]:
        """Get the user's settings (defaults overlaid with stored values)."""
        row = await self._get_settings_row(user)
        merged = self.DEFAULT_SETTINGS.copy()
        if row and row.data:
            merged.update({k: v for k, v in row.data.items() if k in merged})
        return merged

    async def update_settings(
        self,
        user: User,
        settings_update: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Persist settings changes. Unknown keys and null values are ignored."""
        current = await self.get_settings(user)
        for key, value in settings_update.items():
            if value is not None and key in current:
                current[key] = value

        row = await self._get_settings_row(user)
        if row is None:
            self.db.add(UserSettings(user_id=user.id, data=current))
        else:
            row.data = current  # reassign so SQLAlchemy detects the JSON change
        await self.db.commit()
        return current
