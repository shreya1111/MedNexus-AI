"""
SambaNova embedding provider for MedNexus-AI.

Uses SambaNova Cloud's OpenAI-compatible embeddings API. Requires only httpx
(already a dependency) — no torch / sentence-transformers needed.
"""

import sys
import os
import time
from pathlib import Path
from typing import List, Dict, Any

sys.path.append(str(Path(__file__).parent.parent))

from embeddings.base_embedder import BaseEmbedder
from utils.logger import get_logger


class SambaNovaEmbedder(BaseEmbedder):
    """SambaNova Cloud embedding provider (OpenAI-compatible)."""

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.logger = get_logger(__name__)
        self.api_key_env = config.get('api_key_env', 'SAMBANOVA_API_KEY')
        self.base_url = config.get('base_url', 'https://api.sambanova.ai/v1').rstrip('/')
        # E5-Mistral-7B-Instruct is SambaNova's embedding model (4096 dims)
        self.model_name = config.get('model', 'E5-Mistral-7B-Instruct')
        self.batch_size = config.get('batch_size', 32)
        self.timeout = config.get('timeout', 60)
        self.max_retries = config.get('max_retries', 3)
        self.retry_delay = config.get('retry_delay', 2)
        self._api_key = None
        self._client = None

    def initialize(self) -> None:
        """Validate the API key and create the HTTP client."""
        try:
            import httpx

            api_key = os.getenv(self.api_key_env)
            if not api_key:
                raise ValueError(
                    f"API key not found. Set {self.api_key_env} environment variable."
                )
            self._api_key = api_key
            self._client = httpx.Client(
                base_url=self.base_url,
                timeout=self.timeout,
                headers={
                    'Authorization': f'Bearer {api_key}',
                    'Content-Type': 'application/json',
                },
            )
            self.logger.info(f"SambaNova embeddings configured. Model: {self.model_name}")
            self._is_initialized = True

        except ImportError:
            raise RuntimeError("httpx library not installed. Install with: pip install httpx")
        except Exception as e:
            raise RuntimeError(f"Failed to initialize SambaNova API: {e}")

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for a batch of texts via the OpenAI-compatible API."""
        if not self._is_initialized:
            raise RuntimeError("Embedder not initialized. Call initialize() first.")
        if not texts:
            return []

        embeddings: List[List[float]] = []
        for start in range(0, len(texts), self.batch_size):
            chunk = texts[start:start + self.batch_size]
            embeddings.extend(self._embed_chunk(chunk))
        return embeddings

    def _embed_chunk(self, chunk: List[str]) -> List[List[float]]:
        last_error = None
        for attempt in range(self.max_retries):
            try:
                resp = self._client.post(
                    '/embeddings',
                    json={'model': self.model_name, 'input': chunk},
                )
                resp.raise_for_status()
                data = resp.json()['data']
                # Preserve input order (API returns an 'index' per item)
                data.sort(key=lambda d: d.get('index', 0))
                return [item['embedding'] for item in data]
            except Exception as e:  # noqa: BLE001 - retried below
                last_error = e
                self.logger.warning(
                    f"SambaNova embedding attempt {attempt + 1} failed: {e}"
                )
                time.sleep(self.retry_delay * (attempt + 1))
        self.logger.error(f"SambaNova embedding generation failed: {last_error}")
        raise RuntimeError(f"SambaNova embedding generation failed: {last_error}")

    def get_dimension(self) -> int:
        """Get embedding dimension (E5-Mistral-7B-Instruct = 4096)."""
        return self.config.get('dimension', 4096)

    def get_max_batch_size(self) -> int:
        return self.batch_size

    def estimate_tokens(self, text: str) -> int:
        """Rough estimate: ~1 token per 4 characters for English."""
        return len(text) // 4
