"""
Security utilities for authentication and authorization.

Handles JWT tokens, password hashing, and security utilities.
"""

import hashlib
from datetime import timedelta
from typing import Optional, Dict, Any
from uuid import uuid4
import jwt
from passlib.context import CryptContext

from app.core.clock import utcnow
from app.core.config import settings


# Password hashing context (cost factor comes from settings)
pwd_context = CryptContext(
    schemes=["bcrypt"],
    deprecated="auto",
    bcrypt__rounds=settings.BCRYPT_ROUNDS,
)

# bcrypt only uses the first 72 bytes of a password.
MAX_PASSWORD_BYTES = 72


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against a hash. Returns False on any malformed input."""
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (ValueError, TypeError):
        return False


def get_password_hash(password: str) -> str:
    """Hash a password."""
    return pwd_context.hash(password)


# Hash of a random value, verified against when a login names an unknown
# account so the response time does not reveal whether the email exists.
_DUMMY_HASH = pwd_context.hash(uuid4().hex)


def verify_dummy_password(plain_password: str) -> None:
    """Spend the same time as a real password check (timing-attack mitigation)."""
    verify_password(plain_password, _DUMMY_HASH)


def validate_password_strength(password: str) -> str:
    """
    Enforce the password policy.

    Raises:
        ValueError: if the password is too weak or too long for bcrypt.
    """
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_BYTES} bytes")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise ValueError("Password must contain at least one letter and one digit")
    return password


def _create_token(
    data: Dict[str, Any],
    token_type: str,
    expires_delta: timedelta,
) -> str:
    to_encode = data.copy()
    now = utcnow()
    to_encode.update(
        {
            "iat": now,
            "exp": now + expires_delta,
            "type": token_type,
            "jti": str(uuid4()),
        }
    )

    # JWT spec requires "sub" (subject) to be a string; PyJWT enforces
    # this and rejects the token on decode otherwise. Cast here so callers
    # can keep passing numeric user ids.
    if "sub" in to_encode and not isinstance(to_encode["sub"], str):
        to_encode["sub"] = str(to_encode["sub"])

    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_access_token(
    data: Dict[str, Any],
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Create a signed JWT access token."""
    return _create_token(
        data,
        "access",
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )


def create_refresh_token(
    data: Dict[str, Any],
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Create a signed JWT refresh token."""
    return _create_token(
        data,
        "refresh",
        expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )


PURPOSE_PASSWORD_RESET = "password_reset"
PURPOSE_EMAIL_VERIFY = "email_verify"


def password_fingerprint(hashed_password: str) -> str:
    """
    Short digest of the current password hash.

    Embedded in password-reset tokens: once the password changes, the digest no
    longer matches, so each reset link works exactly once.
    """
    return hashlib.sha256(hashed_password.encode("utf-8")).hexdigest()[:16]


def create_purpose_token(
    purpose: str,
    subject: int,
    expires_delta: timedelta,
    **claims: Any,
) -> str:
    """Create a signed single-purpose token (reset / verification links)."""
    return _create_token({"sub": subject, **claims}, purpose, expires_delta)


def decode_purpose_token(token: str, purpose: str) -> Optional[Dict[str, Any]]:
    """Decode a purpose token. Returns None if invalid, expired or for another purpose."""
    payload = decode_token(token)
    if not payload or not verify_token_type(payload, purpose):
        return None
    return payload


def decode_token(token: str) -> Optional[Dict[str, Any]]:
    """Decode and verify a JWT. Returns None if invalid or expired."""
    try:
        return jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            options={"require": ["exp", "iat", "sub", "type"]},
        )
    except jwt.PyJWTError:
        return None


def verify_token_type(payload: Dict[str, Any], expected_type: str) -> bool:
    """Check that the token's ``type`` claim matches the expected type."""
    return payload.get("type") == expected_type
