"""
Documents service for knowledge base management.

Handles document upload, processing, and management. Medical reports share the
``documents`` table but are tagged ``kind="report"`` and are managed by
``ReportsService``; this service only ever sees non-report documents.
"""

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import UploadFile
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.config import settings
from app.core.exceptions import NotFoundError, ServiceError, ValidationError
from app.database.models import Document, User
from app.services.document_processing import (
    metadata_dict,
    process_file,
    processing_error_message,
)
from app.services.upload_utils import (
    public_metadata,
    read_validated_upload,
    safe_unlink,
    sanitize_filename,
)

logger = logging.getLogger(__name__)

REPORT_KIND = "report"
REPORT_SOURCE = "medical_report"  # value written by older versions
RESERVED_SOURCES = {REPORT_SOURCE}


def report_marker():
    """SQL expression: True for rows that are medical reports (NULL-safe)."""
    kind = func.coalesce(Document.extra_data["kind"].as_string(), "")
    source = func.coalesce(Document.extra_data["source"].as_string(), "")
    return or_(kind == REPORT_KIND, source == REPORT_SOURCE)


class DocumentsService:
    """Knowledge-base document management."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.upload_root = Path(settings.UPLOAD_DIR).resolve()
        self.upload_dir = self.upload_root / "documents"
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def _owned(self, user: User, document_id: Optional[int] = None):
        """Query for the user's own, non-report documents."""
        conditions = [Document.user_id == user.id, not_(report_marker())]
        if document_id is not None:
            conditions.append(Document.id == document_id)
        return select(Document).where(*conditions)

    async def _get_owned(self, user: User, document_id: int) -> Document:
        result = await self.db.execute(self._owned(user, document_id))
        document = result.scalar_one_or_none()
        if not document:
            raise NotFoundError("Document not found")
        return document

    async def upload_document(
        self,
        user: User,
        file: UploadFile,
        source: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Upload a document and run it through the processing pipeline."""
        if not settings.ENABLE_FILE_UPLOAD:
            raise ValidationError("File upload is currently disabled")

        source = (source or "manual_upload").strip()[:100] or "manual_upload"
        if source.lower() in RESERVED_SOURCES:
            raise ValidationError(f"'{source}' is a reserved source name")

        upload = await read_validated_upload(file)
        file_path = self.upload_dir / upload.new_stored_name()

        try:
            file_path.write_bytes(upload.content)

            document = Document(
                user_id=user.id,
                filename=file_path.name,
                original_filename=upload.original_filename,
                file_path=str(file_path),
                file_size=upload.size,
                mime_type=upload.mime_type,
                is_processed=False,
                processing_status="pending",
                extra_data={"source": source, "kind": "document"},
            )
            self.db.add(document)
            await self.db.commit()
            await self.db.refresh(document)
        except Exception:
            safe_unlink(str(file_path), self.upload_root)
            logger.exception("document_upload_failed", extra={"user_id": user.id})
            raise ServiceError("Upload failed. Please try again.")

        try:
            result = await process_file(file_path, self.upload_dir, source)
            if result.status in ("success", "partial"):
                document.is_processed = True
                document.processing_status = "completed"
                document.extra_data = {
                    **metadata_dict(result),
                    "source": source,
                    "kind": "document",
                }
                document.checksum = (document.extra_data.get("checksum") or "")[:64] or None
            else:
                document.processing_status = "failed"
                document.processing_error = processing_error_message(result)
        except Exception as e:
            logger.exception("document_processing_failed", extra={"document_id": document.id})
            document.processing_status = "failed"
            document.processing_error = (
                getattr(e, "message", None) or "Document processing failed"
            )[:500]
        await self.db.commit()

        return {
            "id": document.id,
            "filename": document.filename,
            "status": document.processing_status,
            "message": "Document uploaded successfully"
            if document.processing_status == "completed"
            else "Document uploaded but processing failed",
        }

    @staticmethod
    def _summary(doc: Document) -> Dict[str, Any]:
        return {
            "id": doc.id,
            "filename": doc.filename,
            "original_filename": doc.original_filename,
            "file_size": doc.file_size,
            "mime_type": doc.mime_type,
            "is_processed": doc.is_processed,
            "processing_status": doc.processing_status,
            "source": (doc.extra_data or {}).get("source"),
            "created_at": doc.created_at,
            "updated_at": doc.updated_at,
        }

    async def get_documents(
        self,
        user: User,
        page: int = 1,
        page_size: int = 20,
        mime_type: Optional[str] = None,
        source: Optional[str] = None,
        is_processed: Optional[bool] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """List the user's documents with filtering and pagination."""
        filters = [Document.user_id == user.id, not_(report_marker())]
        if mime_type:
            filters.append(Document.mime_type == mime_type)
        if source:
            filters.append(Document.extra_data["source"].as_string() == source)
        if is_processed is not None:
            filters.append(Document.is_processed == is_processed)
        if date_from:
            filters.append(Document.created_at >= date_from)
        if date_to:
            filters.append(Document.created_at <= date_to)

        total = (
            await self.db.execute(select(func.count(Document.id)).where(and_(*filters)))
        ).scalar_one()

        query = (
            select(Document)
            .where(and_(*filters))
            .order_by(Document.created_at.desc(), Document.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        documents = (await self.db.execute(query)).scalars().all()
        return [self._summary(d) for d in documents], total

    async def get_document(self, user: User, document_id: int) -> Dict[str, Any]:
        """Detailed information about one document."""
        document = await self._get_owned(user, document_id)
        return {
            **self._summary(document),
            "processing_error": document.processing_error,
            "metadata": public_metadata(document.extra_data),
            "checksum": document.checksum,
        }

    async def rename_document(
        self,
        user: User,
        document_id: int,
        new_filename: str,
    ) -> Dict[str, Any]:
        """Rename a document's display name (the stored file is unchanged)."""
        document = await self._get_owned(user, document_id)

        name = sanitize_filename(new_filename, default="")
        if not name:
            raise ValidationError("Invalid filename")

        ext = Path(document.original_filename).suffix
        if ext and not name.lower().endswith(ext.lower()):
            name = f"{name}{ext}"
        if len(name) > 255:
            raise ValidationError("Filename is too long")

        document.original_filename = name
        document.updated_at = utcnow()
        await self.db.commit()
        return await self.get_document(user, document_id)

    async def delete_document(self, user: User, document_id: int) -> None:
        """Delete a document, its stored file and derived files."""
        document = await self._get_owned(user, document_id)
        extra = document.extra_data or {}
        paths = [document.file_path, extra.get("output_path"), extra.get("metadata_path")]

        await self.db.delete(document)
        await self.db.commit()

        # Remove files only after the DB change succeeded.
        for p in paths:
            safe_unlink(p, self.upload_root)

    async def download_document(self, user: User, document_id: int) -> Tuple[Path, str]:
        """Resolve the stored file for a download."""
        document = await self._get_owned(user, document_id)

        file_path = Path(document.file_path)
        if not file_path.is_file() or not file_path.resolve().is_relative_to(self.upload_root):
            raise NotFoundError("Document file not found")

        return file_path, document.original_filename

    async def get_document_stats(self, user: User) -> Dict[str, Any]:
        """Aggregate statistics over the user's documents."""
        base = [Document.user_id == user.id, not_(report_marker())]

        total = (
            await self.db.execute(select(func.count(Document.id)).where(*base))
        ).scalar_one()
        processed = (
            await self.db.execute(
                select(func.count(Document.id)).where(*base, Document.is_processed == True)  # noqa: E712
            )
        ).scalar_one()
        total_size = (
            await self.db.execute(select(func.sum(Document.file_size)).where(*base))
        ).scalar_one() or 0
        by_type = {
            row[0]: row[1]
            for row in (
                await self.db.execute(
                    select(Document.mime_type, func.count(Document.id))
                    .where(*base)
                    .group_by(Document.mime_type)
                )
            ).all()
        }

        return {
            "total_documents": total,
            "processed_documents": processed,
            "pending_documents": total - processed,
            "total_size_bytes": total_size,
            "by_type": by_type,
        }
