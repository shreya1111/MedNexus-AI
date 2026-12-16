"""Time helpers.

``datetime.utcnow()`` is deprecated since Python 3.12. The database stores
naive UTC timestamps, so this helper returns a naive datetime that represents
the current UTC time without using the deprecated call.
"""

from datetime import datetime, timezone


def utcnow() -> datetime:
    """Return the current UTC time as a naive ``datetime``."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
