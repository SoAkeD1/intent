"""Company knowledge: index files from knowledge/ into a local vector store.

Embeddings are computed locally (Chroma's built-in MiniLM model), so company
documents are never sent to a cloud service just to be indexed.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .config import path, section

_SUPPORTED = {".txt", ".md", ".pdf", ".docx"}


def _read(file: Path) -> str:
    ext = file.suffix.lower()
    if ext in (".txt", ".md"):
        return file.read_text(encoding="utf-8", errors="ignore")
    if ext == ".pdf":
        from pypdf import PdfReader
        return "\n".join(p.extract_text() or "" for p in PdfReader(str(file)).pages)
    if ext == ".docx":
        import docx
        return "\n".join(p.text for p in docx.Document(str(file)).paragraphs)
    return ""


def chunk(text: str, size: int, overlap: int) -> list[str]:
    """Split on paragraph boundaries, packing paragraphs up to `size` chars."""
    paras = [p.strip() for p in text.replace("\r", "").split("\n\n") if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:                      # very long paragraph: hard split
            chunks.append((cur + "\n\n" + p[:size]).strip() if cur else p[:size])
            cur, p = "", p[size - overlap:]
        if len(cur) + len(p) + 2 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n\n" + p if overlap else p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


_collection = None


def collection():
    global _collection
    if _collection is None:
        import chromadb
        cfg = section("knowledge")
        client = chromadb.PersistentClient(path=str(path(cfg["store"] + "/x").parent))
        _collection = client.get_or_create_collection(cfg["collection"], metadata={"hnsw:space": "cosine"})
    return _collection


def ingest(folder: str | None = None) -> dict:
    """Index new/changed files; remove chunks of deleted files. Returns stats."""
    cfg = section("knowledge")
    root = path((folder or cfg["folder"]) + "/x").parent
    root.mkdir(parents=True, exist_ok=True)
    col = collection()
    stats = {"indexed": 0, "unchanged": 0, "removed": 0, "chunks": 0}
    seen = set()
    for f in sorted(root.rglob("*")):
        if f.suffix.lower() not in _SUPPORTED or not f.is_file():
            continue
        rel = str(f.relative_to(root))
        seen.add(rel)
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        existing = col.get(where={"source": rel}, limit=1)
        if existing["ids"] and existing["metadatas"][0].get("sha") == digest:
            stats["unchanged"] += 1
            continue
        col.delete(where={"source": rel})
        parts = chunk(_read(f), cfg["chunk_chars"], cfg["overlap_chars"])
        if parts:
            col.add(ids=[f"{rel}::{i}" for i in range(len(parts))], documents=parts,
                    metadatas=[{"source": rel, "sha": digest, "chunk": i} for i in range(len(parts))])
        stats["indexed"] += 1
        stats["chunks"] += len(parts)
    for meta in {m["source"] for m in col.get(include=["metadatas"])["metadatas"]} - seen:
        col.delete(where={"source": meta})
        stats["removed"] += 1
    return stats


def search(query: str, top_k: int | None = None) -> list[dict]:
    cfg = section("knowledge")
    col = collection()
    if col.count() == 0:
        return []
    res = col.query(query_texts=[query], n_results=min(top_k or cfg["top_k"], col.count()))
    hits = []
    for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
        relevance = 1 - dist
        if relevance >= cfg["min_relevance"]:
            hits.append({"text": doc, "source": meta["source"], "relevance": round(relevance, 3)})
    return hits
