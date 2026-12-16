"""
Bridge to the document-processing pipeline in ``scripts/processors``.

The pipeline is synchronous (PDF parsing, cleaning), so callers run it through
``process_file`` which executes it in a worker thread and keeps the event loop
free. The pipeline is imported lazily so the API starts without the optional
processing dependencies.
"""

import logging
import sys
from pathlib import Path
from typing import Any, Dict

from starlette.concurrency import run_in_threadpool

from app.core.exceptions import ExternalServiceError

logger = logging.getLogger(__name__)

_SCRIPTS_DIR = Path(__file__).resolve().parents[3] / "scripts"


def _load_document_processor_class():
    scripts_dir = str(_SCRIPTS_DIR)
    if scripts_dir not in sys.path:
        sys.path.append(scripts_dir)
    try:
        from processors.document_processor import DocumentProcessor
    except ImportError as e:
        logger.error("document_processor_import_failed: %s", e)
        raise ExternalServiceError(
            "Document processing is unavailable: required dependencies are not installed"
        )
    return DocumentProcessor


def _process_sync(input_path: Path, output_root: Path, source: str):
    DocumentProcessor = _load_document_processor_class()
    processor = DocumentProcessor(
        output_dir=output_root / "processed",
        metadata_dir=output_root / "metadata",
        enable_cleaning=True,
    )
    return processor.process_document(
        input_path=input_path,
        source=source,
        preserve_structure=False,
    )


async def process_file(input_path: Path, output_root: Path, source: str):
    """Run the processing pipeline for one file in a worker thread."""
    return await run_in_threadpool(_process_sync, input_path, output_root, source)


def processing_error_message(result: Any) -> str:
    """A short, client-safe description of a failed processing run."""
    message = getattr(result, "error_message", None) or "Processing failed"
    return str(message)[:500]


def metadata_dict(result: Any) -> Dict[str, Any]:
    return dict(getattr(result, "metadata", None) or {})
