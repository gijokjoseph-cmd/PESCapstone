"""Knowledge-base management: ingest uploaded files, list / view / edit / delete documents, reindex.

Uploaded documents live in the blob container (see blobstore.py); the retrieval index picks changes up
automatically, so nothing needs to be redeployed.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from typing import Dict, List, Optional

from . import blobstore, convert, llm, pii, retrieval
from .config import DOCS_DIR

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
MAX_CHUNKS = 600
MAX_MARKDOWN = 1_500_000
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv", "txt": "text/plain", "md": "text/markdown",
}


class KnowledgeError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80].strip("-")
    return slug or "document"


def _one_line(value: str, limit: int = 160) -> str:
    return re.sub(r"\s+", " ", value.replace("---", "-")).strip()[:limit]


def compose(title: str, category: str, source_file: str, body: str) -> str:
    front = [f"title: {_one_line(title)}", f"category: {_one_line(category) or 'General'}"]
    if source_file:
        front.append(f"source_file: {_one_line(source_file)}")
    front.append(f"updated: {dt.date.today().isoformat()}")
    return "---\n" + "\n".join(front) + "\n---\n\n" + body.strip() + "\n"


def _check_id(doc_id: str) -> str:
    if not ID_RE.match(doc_id or ""):
        raise KnowledgeError("invalid document id")
    return doc_id


def _embed(chunks: List[retrieval.Chunk]) -> Optional[Dict]:
    vectors = llm.embed([f"{c.title} - {c.section}\n{c.text}" for c in chunks])
    if not vectors or len(vectors) != len(chunks):
        return None
    return {c.id: {"text": c.text, "vec": [round(x, 5) for x in v]} for c, v in zip(chunks, vectors)}


def _write_document(doc_id: str, markdown: str) -> Dict:
    """Chunk, embed and store a Markdown document. Embeddings are written first so a visible .md always has them."""
    chunks = retrieval._chunk_document(doc_id, markdown, source="uploaded")
    if not chunks:
        raise KnowledgeError("the document has no usable content (expected '## Section' blocks)")
    if len(chunks) > MAX_CHUNKS:
        raise KnowledgeError(f"the document produces {len(chunks)} chunks (limit {MAX_CHUNKS}); split it into smaller files")
    backend = blobstore.get_backend()
    embeddings = _embed(chunks)
    if embeddings:
        backend.put(f"emb/{doc_id}.json", json.dumps(embeddings).encode("utf-8"), "application/json")
    else:
        backend.delete(f"emb/{doc_id}.json")  # never leave stale vectors behind
    backend.put(f"md/{doc_id}.md", markdown.encode("utf-8"), "text/markdown; charset=utf-8")
    return {"chunks": len(chunks), "embedded": bool(embeddings), "words": sum(len(c.text.split()) for c in chunks)}


def ingest(filename: str, data: bytes, title: str = "", category: str = "") -> Dict:
    try:
        converted = convert.convert(filename, data)
    except convert.ConvertError as exc:
        raise KnowledgeError(str(exc), 422) from exc
    title = _one_line(title) or converted.title
    doc_id = slugify(title)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(filename.replace("\\", "/")))[:100] or "upload"
    markdown = compose(title, category, safe_name, converted.body)

    try:
        written = _write_document(doc_id, markdown)
        backend = blobstore.get_backend()
        for old in backend.list(f"original/{doc_id}/"):
            if old["name"] != f"original/{doc_id}/{safe_name}":
                backend.delete(old["name"])
        ext = safe_name.rsplit(".", 1)[-1].lower()
        backend.put(f"original/{doc_id}/{safe_name}", data, CONTENT_TYPES.get(ext, "application/octet-stream"))
    except blobstore.BlobError as exc:
        raise KnowledgeError(f"storage error: {exc}", 502) from exc

    warnings = list(converted.warnings)
    if not written["embedded"]:
        warnings.append("embeddings were not generated (set EMBEDDINGS_ENABLED=true and an embeddings deployment); "
                        "keyword + TF-IDF retrieval still works")
    pii_found: Dict[str, int] = {}
    for _, _, entity in pii.detect(markdown):
        pii_found[entity] = pii_found.get(entity, 0) + 1
    if pii_found:
        warnings.append("the document contains personal data patterns ("
                        + ", ".join(f"{k} x{v}" for k, v in pii_found.items())
                        + "); answers are masked, but consider redacting the source")
    retrieval.get_index(force=True)
    return {"id": doc_id, "title": title, "category": category or "General", "kind": converted.kind,
            "source_file": safe_name, "stats": converted.stats, "warnings": warnings, "preview": markdown[:1800],
            **written}


def list_documents() -> Dict:
    index = retrieval.get_index()
    docs: Dict[str, Dict] = {}
    for c in index.chunks:
        d = docs.setdefault(c.doc_id, {"id": c.doc_id, "title": c.title, "category": c.category, "updated": c.updated,
                                       "source": c.source, "file": c.file, "chunks": 0, "embedded": 0, "words": 0})
        d["chunks"] += 1
        d["embedded"] += 1 if c.emb is not None else 0
        d["words"] += len(c.text.split())
    backend = blobstore.get_backend()
    return {"documents": sorted(docs.values(), key=lambda d: (d["source"], d["title"].lower())),
            "chunks": index.n, "embedded_chunks": index.embedded, "storage": backend.name,
            "durable": backend.durable, "remote_error": retrieval.remote_error,
            "max_upload_mb": round(convert.MAX_BYTES / 1_000_000, 1), "formats": list(convert.SUPPORTED)}


def get_document(doc_id: str) -> Dict:
    _check_id(doc_id)
    raw = blobstore.get_backend().get(f"md/{doc_id}.md")
    if raw is not None:
        return {"id": doc_id, "source": "uploaded", "editable": True, "markdown": raw.decode("utf-8", "replace")}
    path = DOCS_DIR / f"{doc_id}.md"
    if path.is_file():
        return {"id": doc_id, "source": "bundled", "editable": False, "markdown": path.read_text(encoding="utf-8")}
    raise KnowledgeError("document not found", 404)


def update_document(doc_id: str, markdown: str) -> Dict:
    _check_id(doc_id)
    backend = blobstore.get_backend()
    if backend.get(f"md/{doc_id}.md") is None:
        raise KnowledgeError("only uploaded documents can be edited (bundled ones are read-only)", 404)
    if not markdown.strip() or len(markdown) > MAX_MARKDOWN:
        raise KnowledgeError("markdown is empty or too large")
    if not markdown.lstrip().startswith("---"):
        raise KnowledgeError("keep the front matter block (--- title/category ---) at the top")
    try:
        written = _write_document(doc_id, markdown.replace("\r\n", "\n"))
    except blobstore.BlobError as exc:
        raise KnowledgeError(f"storage error: {exc}", 502) from exc
    retrieval.get_index(force=True)
    return {"id": doc_id, **written}


def delete_document(doc_id: str) -> Dict:
    _check_id(doc_id)
    backend = blobstore.get_backend()
    if backend.get(f"md/{doc_id}.md") is None:
        raise KnowledgeError("only uploaded documents can be deleted (bundled ones ship with the app)", 404)
    try:
        backend.delete(f"md/{doc_id}.md")
        backend.delete(f"emb/{doc_id}.json")
        for blob in backend.list(f"original/{doc_id}/"):
            backend.delete(blob["name"])
    except blobstore.BlobError as exc:
        raise KnowledgeError(f"storage error: {exc}", 502) from exc
    retrieval.get_index(force=True)
    return {"id": doc_id, "deleted": True, "bundled_version_restored": (DOCS_DIR / f"{doc_id}.md").is_file()}


def reindex() -> Dict:
    index = retrieval.get_index(force=True)
    return {"documents": len({c.doc_id for c in index.chunks}), "chunks": index.n, "embedded_chunks": index.embedded,
            "remote_error": retrieval.remote_error}
