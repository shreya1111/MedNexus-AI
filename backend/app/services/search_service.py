"""
Search service for knowledge base retrieval.

Integrates with the RAG retrieval engine. The retrieval stack (Chroma
collection, embedder, retrievers) is expensive to build, so it is created once
per process and shared. Blocking calls run in a worker thread so they do not
stall the event loop.
"""

import logging
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.exceptions import ExternalServiceError

logger = logging.getLogger(__name__)

# Repo root: backend/app/services/search_service.py -> parents[3]
_PROJECT_ROOT = Path(__file__).resolve().parents[3]

_stack: Optional[SimpleNamespace] = None
_stack_lock = threading.Lock()


def _load_retrieval_stack():
    """
    Lazily import the RAG retrieval stack from the scripts package.

    Imported on demand so the heavy AI/vector dependencies (chromadb,
    sentence-transformers, etc.) are not required just to start the FastAPI
    backend.

    Raises ExternalServiceError (503) if the optional AI stack is not installed.
    """
    project_root = str(_PROJECT_ROOT)
    if project_root not in sys.path:
        sys.path.append(project_root)
    try:
        from scripts.vector_db.collection_manager import CollectionManager
        from scripts.vector_db.retriever import VectorRetriever
        from scripts.vector_db.hybrid_retriever import HybridRetriever
        from scripts.vector_db.query_processor import QueryProcessor
        from scripts.embeddings.provider_factory import ProviderFactory
        from scripts.utils.config_loader import load_yaml_config
    except ImportError as e:
        logger.error("retrieval_stack_import_failed: %s", e)
        raise ExternalServiceError(
            "Knowledge search is unavailable: required AI dependencies are not installed"
        )
    return (
        CollectionManager, VectorRetriever, HybridRetriever,
        QueryProcessor, ProviderFactory, load_yaml_config,
    )


def _get_stack() -> SimpleNamespace:
    """Build the retrieval stack once and reuse it (thread-safe)."""
    global _stack
    if _stack is not None:
        return _stack

    with _stack_lock:
        if _stack is not None:
            return _stack
        try:
            (
                CollectionManager, VectorRetriever, HybridRetriever,
                QueryProcessor, ProviderFactory, load_yaml_config,
            ) = _load_retrieval_stack()

            config_dir = _PROJECT_ROOT / "config"
            retrieval_config = load_yaml_config(config_dir / "retrieval.yaml")
            embedding_config = load_yaml_config(config_dir / "embedding.yaml")

            collection_manager = CollectionManager(retrieval_config)
            collection_manager.get_or_create_collection()

            query_processor = QueryProcessor(retrieval_config)

            provider_config = embedding_config.get("provider", {})
            active_provider = provider_config.get("active", "sentence-transformers")
            provider_settings = provider_config.get(active_provider, {})
            embedder = ProviderFactory.create_embedder(active_provider, provider_settings)
            embedder.initialize()

            vector_retriever = VectorRetriever(retrieval_config, collection_manager)
            # HybridRetriever wraps a VectorRetriever; with no BM25 retriever it
            # degrades to vector-only search.
            hybrid_retriever = HybridRetriever(retrieval_config, vector_retriever)

            _stack = SimpleNamespace(
                collection_manager=collection_manager,
                query_processor=query_processor,
                embedder=embedder,
                vector_retriever=vector_retriever,
                hybrid_retriever=hybrid_retriever,
            )
        except ExternalServiceError:
            raise
        except Exception:
            logger.exception("retrieval_stack_init_failed")
            raise ExternalServiceError(
                "Knowledge search is unavailable: failed to initialize retrieval stack"
            )
    return _stack


def reset_retrieval_stack() -> None:
    """Drop the cached stack (used by tests and after re-indexing)."""
    global _stack
    with _stack_lock:
        _stack = None


class SearchService:
    """Search service for knowledge base retrieval."""

    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------ #
    # Synchronous implementations (run in a worker thread)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _embed(stack: SimpleNamespace, query: str):
        processed = stack.query_processor.process(query)
        return processed, stack.embedder.embed_batch([processed])[0]

    def _vector_search_sync(self, query, top_k, filters) -> Dict[str, Any]:
        stack = _get_stack()
        start = time.time()
        _, embedding = self._embed(stack, query)

        results = stack.vector_retriever.search(
            query_embedding=embedding, top_k=top_k, filters=filters
        )

        # The retriever returns the chunk text under the 'document' key.
        formatted = [
            {
                "chunk_id": r.get("chunk_id", ""),
                "document": r.get("document", ""),
                "content": r.get("document", "") or r.get("text", ""),
                "similarity": r.get("similarity", 0.0),
                "metadata": r.get("metadata", {}),
            }
            for r in results
        ]
        return {
            "query": query,
            "results": formatted,
            "total_results": len(formatted),
            "processing_time_ms": (time.time() - start) * 1000,
        }

    def _hybrid_search_sync(self, query, top_k, vector_weight, bm25_weight, filters) -> Dict[str, Any]:
        stack = _get_stack()
        start = time.time()
        processed, embedding = self._embed(stack, query)

        # Fusion weights are configured on the retriever from retrieval.yaml;
        # HybridRetriever.search() does not accept them per call.
        results = stack.hybrid_retriever.search(
            query_embedding=embedding,
            query_text=processed,
            top_k=top_k,
            filters=filters,
        )

        formatted = [
            {
                "chunk_id": r.get("chunk_id", ""),
                "document": r.get("document", ""),
                "content": r.get("document", "") or r.get("text", ""),
                "similarity": r.get("rrf_score", r.get("similarity", r.get("score", 0.0))),
                "metadata": r.get("metadata", {}),
            }
            for r in results
        ]
        return {
            "query": query,
            "results": formatted,
            "total_results": len(formatted),
            "processing_time_ms": (time.time() - start) * 1000,
            "weights": {"vector": vector_weight, "bm25": bm25_weight},
        }

    def _stats_sync(self) -> Dict[str, Any]:
        stack = _get_stack()
        collection = stack.collection_manager.get_or_create_collection()
        return {
            "total_documents": collection.count(),
            "collection_name": stack.collection_manager.collection_name,
            "embedding_dimension": stack.embedder.get_dimension(),
        }

    # ------------------------------------------------------------------ #
    # Public async API
    # ------------------------------------------------------------------ #
    async def vector_search(
        self,
        query: str,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Vector search."""
        return await run_in_threadpool(self._vector_search_sync, query, top_k, filters)

    async def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
        vector_weight: float = 0.7,
        bm25_weight: float = 0.3,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Hybrid (vector + BM25) search."""
        return await run_in_threadpool(
            self._hybrid_search_sync, query, top_k, vector_weight, bm25_weight, filters
        )

    async def get_stats(self) -> Dict[str, Any]:
        """Knowledge base statistics."""
        return await run_in_threadpool(self._stats_sync)
