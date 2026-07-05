"""
Search service for knowledge base retrieval.

Integrates with the RAG retrieval engine.
"""

import sys
import time
from pathlib import Path
from typing import List, Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError, ValidationError, ExternalServiceError


def _load_retrieval_stack():
    """
    Lazily import the RAG retrieval stack from the scripts package.

    Imported on demand so the heavy AI/vector dependencies (chromadb,
    sentence-transformers, etc.) are not required just to start the FastAPI
    backend. They are only needed when a search endpoint is actually invoked.

    Raises ExternalServiceError (503) if the optional AI stack is not
    installed, so the endpoint returns a handled error instead of a 500.
    """
    project_root = str(Path(__file__).parent.parent.parent.parent)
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
        raise ExternalServiceError(
            "Knowledge search is unavailable: required AI dependencies are not installed",
            details={"reason": str(e)}
        )
    return (
        CollectionManager, VectorRetriever, HybridRetriever,
        QueryProcessor, ProviderFactory, load_yaml_config
    )


class SearchService:
    """Search service for knowledge base retrieval."""

    def __init__(self, db: AsyncSession):
        """
        Initialize search service.

        Args:
            db: Database session
        """
        self.db = db
        self._initialized = False
        self.collection_manager = None
        self.query_processor = None
        self.embedder = None
        self.vector_retriever = None
        self.hybrid_retriever = None

    def _initialize_retrieval(self):
        """Initialize retrieval components lazily."""
        if self._initialized:
            return
        try:
            (
                CollectionManager, VectorRetriever, HybridRetriever,
                QueryProcessor, ProviderFactory, load_yaml_config
            ) = _load_retrieval_stack()

            # Load configs (anchored to repo root, not the backend CWD)
            config_dir = Path(__file__).resolve().parents[3] / "config"
            retrieval_config = load_yaml_config(config_dir / "retrieval.yaml")
            embedding_config = load_yaml_config(config_dir / "embedding.yaml")

            # Initialize collection manager
            self.collection_manager = CollectionManager(retrieval_config)
            self.collection_manager.get_or_create_collection()

            # Initialize query processor
            self.query_processor = QueryProcessor(retrieval_config)

            # Initialize embedder
            provider_config = embedding_config.get('provider', {})
            active_provider = provider_config.get('active', 'sentence-transformers')
            provider_settings = provider_config.get(active_provider, {})

            self.embedder = ProviderFactory.create_embedder(
                active_provider,
                provider_settings
            )
            self.embedder.initialize()

            # Initialize retrievers
            self.vector_retriever = VectorRetriever(
                retrieval_config,
                self.collection_manager
            )

            # HybridRetriever wraps a VectorRetriever (not the CollectionManager);
            # with no BM25 retriever it degrades to vector-only search.
            self.hybrid_retriever = HybridRetriever(
                retrieval_config,
                self.vector_retriever
            )
            self._initialized = True
        except ExternalServiceError:
            raise  # re-raise our own 503 error
        except Exception as e:
            raise ExternalServiceError(
                "Knowledge search is unavailable: failed to initialize retrieval stack",
                details={"reason": str(e)}
            )
    
    async def vector_search(
        self,
        query: str,
        top_k: int = 5,
        filters: Dict[str, Any] = None
    ) -> Dict[str, Any]:
        """
        Perform vector search.
        
        Args:
            query: Search query
            top_k: Number of results
            filters: Optional filters
            
        Returns:
            Search results
        """
        self._initialize_retrieval()
        start_time = time.time()

        # Process query
        processed_query = self.query_processor.process(query)

        # Generate embedding
        query_embedding = self.embedder.embed_batch([processed_query])[0]

        # Search
        results = self.vector_retriever.search(
            query_embedding=query_embedding,
            top_k=top_k,
            filters=filters
        )
        
        # Format results. The retriever returns the chunk text under the
        # 'document' key, so use that for content (fall back to 'text').
        formatted_results = [
            {
                'chunk_id': r.get('chunk_id', ''),
                'document': r.get('document', ''),
                'content': r.get('document', '') or r.get('text', ''),
                'similarity': r.get('similarity', 0.0),
                'metadata': r.get('metadata', {})
            }
            for r in results
        ]

        processing_time = (time.time() - start_time) * 1000

        return {
            'query': query,
            'results': formatted_results,
            'total_results': len(formatted_results),
            'processing_time_ms': processing_time
        }

    async def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
        vector_weight: float = 0.7,
        bm25_weight: float = 0.3,
        filters: Dict[str, Any] = None
    ) -> Dict[str, Any]:
        """
        Perform hybrid search (vector + BM25).
        
        Args:
            query: Search query
            top_k: Number of results
            vector_weight: Weight for vector search
            bm25_weight: Weight for BM25
            filters: Optional filters
            
        Returns:
            Search results
        """
        self._initialize_retrieval()
        start_time = time.time()

        # Process query
        processed_query = self.query_processor.process(query)

        # Generate embedding
        query_embedding = self.embedder.embed_batch([processed_query])[0]

        # Hybrid search. Fusion weights are configured on the retriever from
        # retrieval.yaml; HybridRetriever.search() does not accept them as
        # kwargs, so pass only the supported arguments.
        results = self.hybrid_retriever.search(
            query_embedding=query_embedding,
            query_text=processed_query,
            top_k=top_k,
            filters=filters
        )
        
        # Format results. Hybrid results carry the chunk text under 'document'
        # and a fused 'rrf_score' (falling back to the vector 'similarity').
        formatted_results = [
            {
                'chunk_id': r.get('chunk_id', ''),
                'document': r.get('document', ''),
                'content': r.get('document', '') or r.get('text', ''),
                'similarity': r.get('rrf_score', r.get('similarity', r.get('score', 0.0))),
                'metadata': r.get('metadata', {})
            }
            for r in results
        ]

        processing_time = (time.time() - start_time) * 1000

        return {
            'query': query,
            'results': formatted_results,
            'total_results': len(formatted_results),
            'processing_time_ms': processing_time,
            'weights': {
                'vector': vector_weight,
                'bm25': bm25_weight
            }
        }
    
    async def get_stats(self) -> Dict[str, Any]:
        """
        Get search/knowledge base statistics.
        
        Returns:
            Statistics
        """
        self._initialize_retrieval()
        # Get collection stats
        collection = self.collection_manager.get_or_create_collection()
        total_chunks = collection.count()

        return {
            'total_documents': total_chunks,
            'collection_name': self.collection_manager.collection_name,
            # CollectionManager exposes no dimension attribute; read it from the
            # active embedder instead.
            'embedding_dimension': self.embedder.get_dimension()
        }
