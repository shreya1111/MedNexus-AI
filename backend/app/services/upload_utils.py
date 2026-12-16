"""
Shared helpers for validating and storing uploaded files.

Security rules enforced here:
  * The type is decided by the file extension plus its magic bytes, never by
    the client-supplied ``Content-Type`` (trivially spoofable).
  * The stored name is a random UUID plus a whitelisted extension, so the
    client cannot influence the path on disk.
  * The body is read with a hard size cap, so an oversized upload is rejected
    without being loaded into memory first.
  * Deletion is restricted to the upload root, so a tampered database row
    cannot be used to remove arbitrary files.
"""

import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from fastapi import UploadFile

from app.core.config import settings
from app.core.exceptions import ValidationError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FileType:
    mime: str
    magic: Tuple[bytes, ...] = ()  # accepted leading bytes; empty = text format


# The document processing pipeline (scripts/processors/text_extractor.py) can
# read exactly these formats. Accepting more (e.g. .docx) would only store files
# that always fail processing.
FILE_TYPES: Dict[str, FileType] = {
    ".pdf": FileType("application/pdf", (b"%PDF",)),
    ".txt": FileType("text/plain"),
    ".md": FileType("text/markdown"),
}

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

# Keys the document processor stores that expose server paths.
INTERNAL_METADATA_KEYS = {"input_path", "output_path", "metadata_path"}


def allowed_extensions() -> set:
    """Extensions enabled by both the pipeline and the ALLOWED_EXTENSIONS setting."""
    configured = {f".{e}" for e in settings.get_allowed_extensions()}
    return set(FILE_TYPES) & configured if configured else set(FILE_TYPES)


def sanitize_filename(name: str, default: str = "upload") -> str:
    """Strip directories and control characters; cap the length at 255."""
    base = Path(name.replace("\\", "/")).name
    base = _CONTROL_CHARS.sub("", base).strip().strip(".")
    if not base:
        base = default
    if len(base) > 255:
        suffix = Path(base).suffix[:16]
        base = base[: 255 - len(suffix)] + suffix
    return base


@dataclass
class ValidatedUpload:
    content: bytes
    original_filename: str
    extension: str
    mime_type: str

    @property
    def size(self) -> int:
        return len(self.content)

    def new_stored_name(self) -> str:
        return f"{uuid.uuid4()}{self.extension}"


async def read_validated_upload(file: UploadFile) -> ValidatedUpload:
    """
    Read and validate an uploaded file.

    Raises:
        ValidationError: for a missing name, disallowed type, empty or
            oversized file, or content that does not match its extension.
    """
    if not file.filename:
        raise ValidationError("Filename is required")

    original = sanitize_filename(file.filename)
    ext = Path(original).suffix.lower()
    permitted = allowed_extensions()
    if ext not in permitted:
        raise ValidationError(
            f"File type not allowed. Allowed: {', '.join(sorted(permitted))}"
        )

    max_size = settings.MAX_UPLOAD_SIZE
    content = await file.read(max_size + 1)  # +1 so "too large" is detectable
    if len(content) > max_size:
        raise ValidationError(f"File too large. Maximum size: {max_size // (1024 * 1024)}MB")
    if not content:
        raise ValidationError("File is empty")

    file_type = FILE_TYPES[ext]
    if file_type.magic:
        if not any(content.startswith(sig) for sig in file_type.magic):
            raise ValidationError(f"File content does not match its '{ext}' extension")
    elif b"\x00" in content[:8192]:
        # Plain-text formats must not contain binary data.
        raise ValidationError(f"File content does not look like a '{ext}' text file")

    return ValidatedUpload(
        content=content,
        original_filename=original,
        extension=ext,
        mime_type=file_type.mime,
    )


def is_within(path: Path, root: Path) -> bool:
    """True if ``path`` resolves to a location inside ``root``."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def safe_unlink(path_like: Optional[str], root: Path) -> None:
    """Delete a file only if it lives under ``root``. Never raises."""
    if not path_like:
        return
    path = Path(path_like)
    if not is_within(path, root):
        logger.warning("refusing_to_delete_outside_upload_root", extra={"path": str(path)})
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("file_delete_failed", exc_info=True)


def public_metadata(extra_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Document metadata without server-side file paths."""
    if not extra_data:
        return extra_data
    return {k: v for k, v in extra_data.items() if k not in INTERNAL_METADATA_KEYS}
