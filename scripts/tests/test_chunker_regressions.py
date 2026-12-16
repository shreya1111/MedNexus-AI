"""
Regression tests for chunker bugs that made ingestion hang or lose text.

* FixedChunker / RecursiveChunker._split_by_characters re-emitted the final
  chunk forever when overlap > 0 (infinite loop, unbounded memory).
* FixedChunker dropped everything after the first chunk for text without
  whitespace (the word-boundary snap jumped to the end of the text).
"""

import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from chunkers.fixed_chunker import FixedChunker  # noqa: E402
from chunkers.recursive_chunker import RecursiveChunker  # noqa: E402


def run_with_timeout(fn, seconds=10):
    """Run fn in a thread; fail instead of hanging the test run."""
    box = {}

    def target():
        box["result"] = fn()

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    assert not t.is_alive(), f"did not finish within {seconds}s (infinite loop?)"
    return box["result"]


@pytest.mark.parametrize("overlap", [0, 10, 50, 99])
@pytest.mark.parametrize("word_boundary", [True, False])
def test_fixed_chunker_terminates_and_covers_text(overlap, word_boundary):
    chunker = FixedChunker(chunk_size=100, chunk_overlap=overlap, word_boundary=word_boundary,
                           minimum_chunk_length=1)
    # Non-repeating text, so a repeated chunk can only come from a loop bug.
    text = " ".join(f"word{i}" for i in range(200))
    chunks = run_with_timeout(lambda: chunker.chunk_text(text, "doc", "test"))

    assert len(chunks) > 1
    assert chunks[0].text.strip().startswith("word0")
    assert chunks[-1].text.strip().endswith("word199")
    assert len({c.text for c in chunks}) == len(chunks), "duplicate chunks emitted"


def test_fixed_chunker_keeps_text_without_whitespace():
    chunker = FixedChunker(chunk_size=100, chunk_overlap=10, word_boundary=True, minimum_chunk_length=1)
    text = "x" * 450
    chunks = run_with_timeout(lambda: chunker.chunk_text(text, "doc", "test"))

    assert len(chunks) >= 4
    covered = "".join(c.text for c in chunks)
    assert len(covered) >= len(text)


def test_fixed_chunker_overlap_larger_than_chunk_size_still_terminates():
    chunker = FixedChunker(chunk_size=50, chunk_overlap=80, word_boundary=False, minimum_chunk_length=1)
    chunks = run_with_timeout(lambda: chunker.chunk_text("word " * 100, "doc", "test"))
    assert chunks


@pytest.mark.parametrize("overlap", [0, 25, 75])
def test_recursive_character_split_terminates_and_covers_text(overlap):
    chunker = RecursiveChunker(chunk_size=100, chunk_overlap=overlap, minimum_chunk_length=1)
    text = "a" * 1000
    pieces = run_with_timeout(lambda: chunker._split_by_characters(text))

    assert pieces[0].startswith("a")
    assert len(pieces) < 200  # bounded
    step = 100 - overlap
    assert len(pieces) == -(-(len(text) - 100) // step) + 1  # ceil((n - size) / step) + 1
    assert sum(len(p) for p in pieces) >= len(text)
