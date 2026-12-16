"""
Administrative command line.

    python -m app.cli create-superuser --email admin@example.com --name "Admin"

The password is read from the ``ADMIN_PASSWORD`` environment variable or, when
that is not set, prompted for without echo. It is never taken from a command
line argument (those are visible to other users in the process list).
"""

import argparse
import asyncio
import getpass
import os
import sys

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select

from app.core.security import get_password_hash, validate_password_strength
from app.database.models import User, UserRole
from app.database.session import AsyncSessionLocal, close_db, init_db
from app.services.auth_service import AuthService, normalize_email
from app.core.config import settings


async def create_superuser(email: str, full_name: str, password: str) -> str:
    """Create a superuser, or promote an existing account. Returns a status message."""
    email = normalize_email(TypeAdapter(EmailStr).validate_python(email))
    validate_password_strength(password)

    if settings.AUTO_CREATE_TABLES:
        await init_db()

    async with AsyncSessionLocal() as session:
        existing = await AuthService(session).get_user_by_email(email)
        if existing:
            existing.is_superuser = True
            existing.is_active = True
            existing.is_verified = True
            existing.role = UserRole.ADMINISTRATOR
            existing.hashed_password = get_password_hash(password)
            await session.commit()
            return f"Updated existing user {email} to superuser"

        session.add(
            User(
                email=email,
                full_name=full_name,
                hashed_password=get_password_hash(password),
                role=UserRole.ADMINISTRATOR,
                is_active=True,
                is_verified=True,
                is_superuser=True,
            )
        )
        await session.commit()
        return f"Created superuser {email}"


async def _run(args: argparse.Namespace) -> int:
    try:
        if args.command == "create-superuser":
            password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Password: ")
            if not os.environ.get("ADMIN_PASSWORD") and password != getpass.getpass("Repeat password: "):
                print("Passwords do not match", file=sys.stderr)
                return 1
            print(await create_superuser(args.email, args.name, password))
        return 0
    except (ValueError, ValidationError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    finally:
        await close_db()


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-superuser", help="create or promote an administrator account")
    p.add_argument("--email", required=True)
    p.add_argument("--name", default="Administrator")

    return asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
