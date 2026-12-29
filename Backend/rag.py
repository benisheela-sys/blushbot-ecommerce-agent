import hashlib
import json
import os
import re
import threading
from typing import List, Optional, Tuple

import faiss
import numpy as np
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "Data")
FAQ_PATH = os.path.join(DATA_DIR, "FAQ_Questions.txt")
CACHE_DIR = os.path.join(os.getenv("BLUSHBOT_DATA_DIR") or DATA_DIR, "faiss_cache")

INDEX_PATH = os.path.join(CACHE_DIR, "faq.index")
CHUNKS_PATH = os.path.join(CACHE_DIR, "faq_chunks.json")
HASH_PATH = os.path.join(CACHE_DIR, "faq.sha256")

EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")

_lock = threading.Lock()
_cached_index: Optional[faiss.Index] = None
_cached_chunks: Optional[List[str]] = None
_cached_hash: Optional[str] = None
_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set in the environment.")
        _client = OpenAI(api_key=api_key)
    return _client


def _compute_file_hash(filepath: str) -> str:
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _split_long_text(text: str, max_chars: int = 800, overlap: int = 120) -> List[str]:
    if len(text) <= max_chars:
        return [text]
    pieces: List[str] = []
    start = 0
    while start < len(text):
        end = start + max_chars
        pieces.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(0, end - overlap)
    return [p for p in pieces if p]


def _load_faq_chunks(filepath: str) -> List[str]:
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"FAQ knowledge base not found at: {filepath}")

    with open(filepath, "r", encoding="utf-8") as f:
        raw_text = f.read().strip()

    if not raw_text:
        return []

    raw_blocks = [b.strip() for b in re.split(r"\n\s*\n+", raw_text) if b.strip()]
    if len(raw_blocks) == 1:
        raw_blocks = [
            b.strip()
            for b in re.split(r"\n(?=(?:Q\d*[:.\)]|\d+\.\s))", raw_text)
            if b.strip()
        ]

    chunks: List[str] = []
    for block in raw_blocks:
        chunks.extend(_split_long_text(block))
    return chunks


def _embed_texts(texts: List[str]) -> np.ndarray:
    client = _get_client()
    response = client.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    vectors = np.ascontiguousarray(
        [item.embedding for item in response.data],
        dtype=np.float32,
    )
    faiss.normalize_L2(vectors)
    return vectors


def _load_or_build_index(force_rebuild: bool = False) -> Tuple[faiss.Index, List[str]]:
    global _cached_index, _cached_chunks, _cached_hash

    with _lock:
        current_hash = _compute_file_hash(FAQ_PATH)

        if (
            not force_rebuild
            and _cached_index is not None
            and _cached_chunks is not None
            and _cached_hash == current_hash
        ):
            return _cached_index, _cached_chunks

        if (
            not force_rebuild
            and os.path.exists(INDEX_PATH)
            and os.path.exists(CHUNKS_PATH)
            and os.path.exists(HASH_PATH)
        ):
            try:
                with open(HASH_PATH, "r", encoding="utf-8") as f:
                    saved_hash = f.read().strip()
                if saved_hash == current_hash:
                    index = faiss.read_index(INDEX_PATH)
                    with open(CHUNKS_PATH, "r", encoding="utf-8") as f:
                        chunks = json.load(f)
                    _cached_index = index
                    _cached_chunks = chunks
                    _cached_hash = current_hash
                    return index, chunks
            except Exception:
                pass

        chunks = _load_faq_chunks(FAQ_PATH)
        if not chunks:
            raise ValueError("FAQ_Questions.txt is empty; cannot build FAISS index.")

        embeddings = _embed_texts(chunks)
        dim = embeddings.shape[1]
        index = faiss.IndexFlatIP(dim)
        index.add(embeddings)

        os.makedirs(CACHE_DIR, exist_ok=True)
        faiss.write_index(index, INDEX_PATH)
        with open(CHUNKS_PATH, "w", encoding="utf-8") as f:
            json.dump(chunks, f, ensure_ascii=False, indent=2)
        with open(HASH_PATH, "w", encoding="utf-8") as f:
            f.write(current_hash)

        _cached_index = index
        _cached_chunks = chunks
        _cached_hash = current_hash
        return index, chunks


def search_faqs(question: str, top_k: int = 4, min_score: float = 0.25) -> str:
    """Search ONLY Backend/Data/FAQ_Questions.txt via FAISS semantic similarity."""
    query = (question or "").strip()
    if not query:
        return "Please provide a specific question about store policies, shipping, returns, or products."

    try:
        index, chunks = _load_or_build_index()
    except FileNotFoundError as exc:
        return f"FAQ knowledge base unavailable: {exc}"
    except Exception as exc:
        return f"Unable to load FAQ search index: {exc}"

    k = min(max(1, top_k), len(chunks))
    query_vec = _embed_texts([query])
    scores, indices = index.search(query_vec, k)

    matches: List[str] = []
    for score, idx in zip(scores[0], indices[0]):
        if idx < 0 or idx >= len(chunks):
            continue
        if float(score) < min_score:
            continue
        matches.append(f"[Relevance: {score:.2f}]\n{chunks[idx]}")

    if not matches:
        return (
            "NO_FAQ_MATCH: This information is not covered in Backend/Data/FAQ_Questions.txt. "
            "Do NOT guess or invent policy rules—politely inform the customer that this detail is not listed "
            "in our official FAQ documentation and offer to escalate their query to support (beni.sheela@gmail.com)."
        )

    return "Official FAQ Document Excerpts (Backend/Data/FAQ_Questions.txt):\n\n" + "\n\n---\n\n".join(matches)


def rebuild_faq_index() -> str:
    _, chunks = _load_or_build_index(force_rebuild=True)
    return f"Rebuilt FAISS FAQ index with {len(chunks)} chunks."


query_faq_faiss = search_faqs