"""Local CPU-only Semantic Knowledge Base (RAG) using FastEmbed + ChromaDB + pypdf.

Stores embeddings locally under data/rag_db/ (excluded from public release builds).
Degrades gracefully if optional packages are unavailable.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
import re
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KNOWLEDGE_DIR = _PROJECT_ROOT / "data" / "knowledge"
DEFAULT_DB_DIR = _PROJECT_ROOT / "data" / "rag_db"
EMBED_MODEL_NAME = os.environ.get("JARVIS_EMBED_MODEL", "BAAI/bge-small-en-v1.5")

SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".py", ".csv", ".json"}
_MAX_FILE_BYTES = 25 * 1024 * 1024  # 25 MB safety cap per file

_LOCK = threading.Lock()
_EMBEDDER = None
_EMBEDDER_FAILED = False
_CLIENTS: dict[str, object] = {}


def is_available() -> bool:
    try:
        import chromadb  # noqa: F401
        import fastembed  # noqa: F401
        return True
    except Exception:
        return False


def _get_embedder():
    global _EMBEDDER, _EMBEDDER_FAILED
    if _EMBEDDER is not None or _EMBEDDER_FAILED:
        return _EMBEDDER
    with _LOCK:
        if _EMBEDDER is not None or _EMBEDDER_FAILED:
            return _EMBEDDER
        try:
            from fastembed import TextEmbedding
            _EMBEDDER = TextEmbedding(model_name=EMBED_MODEL_NAME)
            logger.info("FastEmbed ONNX model loaded: %s", EMBED_MODEL_NAME)
        except Exception as exc:
            _EMBEDDER_FAILED = True
            logger.warning("FastEmbed unavailable: %s", exc)
    return _EMBEDDER


def _get_collection(db_dir: Path | None = None):
    target = str((db_dir or DEFAULT_DB_DIR).resolve())
    with _LOCK:
        if target not in _CLIENTS:
            import chromadb
            Path(target).mkdir(parents=True, exist_ok=True)
            client = chromadb.PersistentClient(path=target)
            _CLIENTS[target] = client
        client = _CLIENTS[target]
        return client.get_or_create_collection(
            name="jarvis_knowledge",
            metadata={"hnsw:space": "cosine"},
        )


def _manifest_path(db_dir: Path | None = None) -> Path:
    return (db_dir or DEFAULT_DB_DIR) / "manifest.json"


def _load_manifest(db_dir: Path | None = None) -> dict:
    mp = _manifest_path(db_dir)
    if not mp.exists():
        return {}
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_manifest(manifest: dict, db_dir: Path | None = None) -> None:
    mp = _manifest_path(db_dir)
    mp.parent.mkdir(parents=True, exist_ok=True)
    tmp = mp.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, mp)


def _read_file_text(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(file_path))
        pages = []
        for idx, page in enumerate(reader.pages, 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Page {idx}]\n{txt}")
        return "\n\n".join(pages)
    return file_path.read_text(encoding="utf-8", errors="ignore")


def _chunk_text(text: str, chunk_size: int = 700, overlap: int = 120) -> list[str]:
    cleaned = re.sub(r"\r\n?", "\n", text or "")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if not cleaned:
        return []
    chunks = []
    start = 0
    n = len(cleaned)
    while start < n:
        end = min(n, start + chunk_size)
        if end < n:
            split_at = cleaned.rfind("\n", start + chunk_size // 2, end)
            if split_at == -1:
                split_at = cleaned.rfind(". ", start + chunk_size // 2, end)
            if split_at != -1:
                end = split_at + 1
        piece = cleaned[start:end].strip()
        if len(piece) >= 25:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def _file_signature(file_path: Path) -> str:
    st = file_path.stat()
    return f"{st.st_size}:{int(st.st_mtime)}"


def index_path(
    target_path: str | Path | None = None,
    *,
    db_dir: Path | None = None,
    force: bool = False,
) -> dict:
    """Index a single file or all supported files inside a directory."""
    embedder = _get_embedder()
    if embedder is None:
        return {"ok": False, "message": "Local RAG embedding engine unavailable."}

    target = Path(target_path) if target_path else DEFAULT_KNOWLEDGE_DIR
    if not target_path:
        target.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        return {"ok": False, "message": f"Path nahi mila: {target}"}

    files: list[Path] = []
    if target.is_file():
        if target.suffix.lower() in SUPPORTED_EXTENSIONS:
            files.append(target)
    else:
        for p in target.rglob("*"):
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS:
                try:
                    if p.stat().st_size <= _MAX_FILE_BYTES:
                        files.append(p)
                except OSError:
                    continue

    collection = _get_collection(db_dir)
    manifest = _load_manifest(db_dir)
    indexed_files = 0
    skipped_files = 0
    total_chunks = 0
    errors = 0

    for fp in files:
        key = str(fp.resolve())
        sig = _file_signature(fp)
        old_entry = manifest.get(key)
        if not force and old_entry and old_entry.get("sig") == sig:
            skipped_files += 1
            continue

        try:
            text = _read_file_text(fp)
            chunks = _chunk_text(text)
            if old_entry and old_entry.get("ids"):
                try:
                    collection.delete(ids=old_entry["ids"])
                except Exception:
                    pass
            if not chunks:
                manifest[key] = {"sig": sig, "name": fp.name, "ids": []}
                skipped_files += 1
                continue

            prefix = hashlib.md5(key.encode("utf-8")).hexdigest()[:12]
            ids = [f"{prefix}_{i}" for i in range(len(chunks))]
            with _LOCK:
                vectors = [vec.tolist() for vec in embedder.embed(chunks)]
            metadatas = [
                {"source": fp.name, "path": key, "chunk": i}
                for i in range(len(chunks))
            ]
            collection.upsert(ids=ids, documents=chunks, embeddings=vectors, metadatas=metadatas)
            manifest[key] = {"sig": sig, "name": fp.name, "ids": ids}
            indexed_files += 1
            total_chunks += len(chunks)
        except Exception as exc:
            errors += 1
            logger.warning("RAG indexing failed for %s: %s", fp, exc)

    _save_manifest(manifest, db_dir)
    return {
        "ok": True,
        "indexed_files": indexed_files,
        "skipped_files": skipped_files,
        "chunks_added": total_chunks,
        "errors": errors,
        "total_tracked_files": len(manifest),
        "target": str(target),
    }


def search_knowledge(
    query: str,
    *,
    top_k: int = 3,
    max_distance: float = 0.52,
    db_dir: Path | None = None,
) -> list[dict]:
    """Semantic search over indexed local PDFs/notes. Lower distance = better match."""
    q = (query or "").strip()
    if len(q) < 3:
        return []
    db_path = db_dir or DEFAULT_DB_DIR
    if not db_path.exists():
        return []
    embedder = _get_embedder()
    if embedder is None:
        return []
    try:
        collection = _get_collection(db_dir)
        count = collection.count()
        if count <= 0:
            return []
        with _LOCK:
            q_vec = next(embedder.embed([q])).tolist()
        res = collection.query(
            query_embeddings=[q_vec],
            n_results=min(top_k, count),
            include=["documents", "metadatas", "distances"],
        )
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        hits = []
        for doc, meta, dist in zip(docs, metas, dists):
            d = float(dist)
            if d <= max_distance:
                hits.append({
                    "source": (meta or {}).get("source", "local_note"),
                    "path": (meta or {}).get("path", ""),
                    "distance": round(d, 4),
                    "text": str(doc or "").strip(),
                })
        return hits
    except Exception as exc:
        logger.debug("RAG search skipped: %s", exc)
        return []


def has_indexed_documents(*, db_dir: Path | None = None) -> bool:
    manifest = _load_manifest(db_dir)
    return any(bool(v.get("ids")) for v in manifest.values())


def build_rag_prompt_context(
    query: str,
    *,
    top_k: int = 3,
    max_distance: float = 0.40,
    db_dir: Path | None = None,
) -> str:
    """Return a concise grounded context block for LLM calls when relevant local docs match."""
    if not has_indexed_documents(db_dir=db_dir):
        return ""
    hits = search_knowledge(query, top_k=top_k, max_distance=max_distance, db_dir=db_dir)
    if not hits:
        return ""
    lines = ["LOCAL KNOWLEDGE BASE EXCERPTS (from user's indexed PDFs/notes ? cite filename if used):"]
    for idx, h in enumerate(hits, 1):
        snippet = h["text"].replace("\n", " ")[:420]
        lines.append(f"{idx}. [{h['source']}] {snippet}")
    return "\n".join(lines)


def get_status(*, db_dir: Path | None = None) -> str:
    manifest = _load_manifest(db_dir)
    files = [v.get("name", "unknown") for v in manifest.values() if v.get("ids")]
    total_chunks = sum(len(v.get("ids") or []) for v in manifest.values())
    if not files:
        return (
            f"Local knowledge base abhi khali hai. Apne PDFs ya notes '{DEFAULT_KNOWLEDGE_DIR}' "
            "folder mein daal kar 'index knowledge' boliye."
        )
    sample = ", ".join(files[:5])
    more = f" (+{len(files) - 5} more)" if len(files) > 5 else ""
    return f"Local knowledge base mein {len(files)} files ({total_chunks} chunks) indexed hain: {sample}{more}."
