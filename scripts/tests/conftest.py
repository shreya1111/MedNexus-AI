"""Shared pytest configuration for the RAG pipeline tests."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def _no_stray_directories(monkeypatch):
    """
    CollectionManager creates its persist directory (resolved against the repo
    root) when constructed. Tests that build one with fake paths such as
    'test_storage' would otherwise litter the repository with empty folders.
    """
    try:
        import vector_db.collection_manager as collection_manager
    except Exception:  # optional AI dependencies not installed
        return
    monkeypatch.setattr(collection_manager, "ensure_directory", lambda path: path, raising=False)
