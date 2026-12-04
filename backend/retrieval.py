"""Hybrid retrieval: BM25 + sparse TF-IDF vectors (+ optional API embeddings), RRF fusion, re-ranking.

Pure Python so it fits comfortably inside a Vercel serverless function. The index merges the bundled
data/docs/*.md with documents uploaded to the knowledge container (see blobstore.py / knowledge.py) and is
rebuilt automatically when that container changes, so uploads need no redeploy.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from . import blobstore, llm
from .config import DOCS_DIR, EMBEDDINGS_FILE, env_int

STOPWORDS = set("""a an the and or but if of to in on at by for with from as is are was were be been being do does did
i me my we our you your it its this that these those what which who whom how when where why can could should would
will shall may might must there their they them he she his her not no yes any some many much more most also about
into than then so such per get got have has had please tell give need want long""".split())

SYNONYMS: Dict[str, List[str]] = {
    "vacation": ["annual", "leave"], "holiday": ["annual", "leave"], "pto": ["annual", "leave"],
    "wfh": ["remote", "hybrid"], "telework": ["remote"], "reimburse": ["expense", "claim"],
    "reimbursement": ["expense", "claim"], "refund": ["reimburse", "expense"], "computer": ["laptop", "device"],
    "laptop": ["device"], "mfa": ["multi-factor", "authenticator"], "2fa": ["multi-factor", "authenticator"],
    "phishing": ["suspicious", "email"], "breach": ["incident", "personal"], "outage": ["incident", "severity"],
    "salary": ["compensation"], "resign": ["notice", "period"], "quit": ["notice", "period"],
    "vpn": ["remote"], "unlock": ["locked", "reset"], "insurance": ["health", "benefits"],
    "buy": ["purchase", "procurement"], "supplier": ["vendor"], "po": ["purchase", "order"],
    "country": ["outside", "india"], "abroad": ["outside", "india"], "overseas": ["outside", "india"],
    "expiry": ["expire"], "length": ["characters", "long"], "rule": ["requirement"], "requirement": ["rule"],
}

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:,\d{3})*(?:\.\d+)?(?:-[a-z0-9]+)*")
_NUMBER_RE = re.compile(r"^\d[\d,]*(?:\.\d+)?$")


def _norm_number(tok: str) -> str:
    """12,000 -> 12000 and 14000.50 -> 14000.5, so formatting differences never look like new facts."""
    if not _NUMBER_RE.match(tok):
        return tok
    tok = tok.replace(",", "")
    return tok.rstrip("0").rstrip(".") if "." in tok else tok


def stem(tok: str) -> str:
    if len(tok) > 5 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("ed"):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def tokenize(text: str, keep_stop: bool = False) -> List[str]:
    toks = _TOKEN_RE.findall(text.lower())
    return [stem(_norm_number(t)) for t in toks if keep_stop or t not in STOPWORDS]


def expand(tokens: Sequence[str]) -> List[str]:
    extra: List[str] = []
    for t in tokens:
        extra.extend(stem(s) for s in SYNONYMS.get(t, []))
    return list(tokens) + [e for e in extra if e not in tokens]


@dataclass
class Chunk:
    id: str
    doc_id: str
    title: str
    category: str
    section: str
    text: str
    updated: str = ""
    source: str = "bundled"
    file: str = ""
    tokens: List[str] = field(default_factory=list)
    tf: Counter = field(default_factory=Counter)
    vec: Dict[str, float] = field(default_factory=dict)
    emb: Optional[List[float]] = None


@dataclass
class Hit:
    chunk: Chunk
    bm25: float = 0.0
    vec: float = 0.0
    emb: float = 0.0
    rrf: float = 0.0
    coverage: float = 0.0
    score: float = 0.0

    @property
    def relevance(self) -> float:
        """Absolute 0-1 relevance used for abstain gating (lexical coverage blended with vector similarity)."""
        return 0.65 * self.coverage + 0.35 * min(1.0, self.vec / 0.4)


def _parse_front_matter(raw: str) -> tuple:
    meta: Dict[str, str] = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            _, fm, body = parts
            for line in fm.strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
    return meta, body.strip()


def _split_long(text: str, max_words: int = 110) -> List[str]:
    if len(text.split()) <= max_words:
        return [text]
    joiner = "\n" if "\n" in text else " "
    units: List[str] = []
    for line in text.split("\n"):
        if line.strip():
            units.extend(re.split(r"(?<=[.!?])\s+", line.strip()))
    parts, cur = [], []
    for s in units:
        cur.append(s)
        if sum(len(x.split()) for x in cur) >= max_words:
            parts.append(joiner.join(cur))
            cur = cur[-1:]  # one-unit overlap
    if cur and (not parts or joiner.join(cur) != parts[-1]):
        parts.append(joiner.join(cur))
    return parts


def _chunk_document(doc_id: str, raw: str, source: str = "bundled") -> List[Chunk]:
    meta, body = _parse_front_matter(raw)
    chunks: List[Chunk] = []
    sections = re.split(r"^## +", body, flags=re.M)
    for sec in sections:
        if not sec.strip():
            continue
        heading, _, text = sec.partition("\n")
        for part in _split_long(text.strip()):
            chunks.append(Chunk(id=f"{doc_id}#{len(chunks)}", doc_id=doc_id, title=meta.get("title", doc_id),
                                category=meta.get("category", ""), section=heading.strip(), text=part,
                                updated=meta.get("updated", ""), source=source, file=meta.get("source_file", "")))
    return chunks


class Index:
    def __init__(self, chunks: List[Chunk], stored_embeddings: Optional[Dict] = None):
        self.chunks = chunks
        self.n = len(chunks)
        df: Counter = Counter()
        for c in chunks:
            c.tokens = tokenize(f"{c.title} {c.section} {c.text}")
            c.tf = Counter(c.tokens)
            df.update(c.tf.keys())
        self.df = df
        self.avgdl = sum(len(c.tokens) for c in chunks) / max(self.n, 1)
        self.idf = {t: math.log(1 + (self.n - d + 0.5) / (d + 0.5)) for t, d in df.items()}
        self.max_idf = math.log(1 + self.n + 0.5)
        feats = [self._features(c.tokens) for c in chunks]
        self.fdf: Counter = Counter()
        for f in feats:
            self.fdf.update(f.keys())
        for c, f in zip(chunks, feats):
            c.vec = self._weigh(f)
        self.embedded = self._attach_embeddings(stored_embeddings or {})
        self.has_embeddings = self.embedded > 0

    def idf_of(self, term: str) -> float:
        return self.idf.get(term, self.max_idf)

    @staticmethod
    def _features(tokens: Sequence[str]) -> Counter:
        feats: Counter = Counter(tokens)
        feats.update(f"{a}_{b}" for a, b in zip(tokens, tokens[1:]))
        for t in tokens:
            if len(t) >= 5:
                feats.update(f"#{t[i:i + 4]}" for i in range(len(t) - 3))
        return feats

    def _vectorise(self, tokens: Sequence[str]) -> Dict[str, float]:
        return self._weigh(self._features(tokens))

    def _weigh(self, feats: Counter) -> Dict[str, float]:
        vec = {f: (1 + math.log(c)) * math.log(1 + self.n / (self.fdf.get(f, 0) + 0.5))
               for f, c in feats.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {f: v / norm for f, v in vec.items()}

    def _attach_embeddings(self, stored: Dict) -> int:
        """Attach stored vectors to chunks whose text is unchanged; returns how many chunks have one."""
        found = 0
        for c in self.chunks:
            entry = stored.get(c.id)
            if entry and entry.get("text") == c.text:
                c.emb = entry["vec"]
                found += 1
        return found

    def bm25(self, q_tokens: Sequence[str], chunk: Chunk, k1: float = 1.5, b: float = 0.75) -> float:
        score = 0.0
        dl = len(chunk.tokens)
        for t in set(q_tokens):
            f = chunk.tf.get(t, 0)
            if f:
                score += self.idf_of(t) * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / self.avgdl))
        return score

    def coverage(self, original: Sequence[str], chunk: Chunk) -> float:
        return self.coverage_of(original, chunk.tf)

    def coverage_of(self, original: Sequence[str], present) -> float:
        """IDF-weighted share of the user's query terms (or their synonyms) found in `present`."""
        total = matched = 0.0
        for t in set(original):
            w = self.idf_of(t)
            total += w
            alts = [t] + [stem(s) for s in SYNONYMS.get(t, [])]
            if any(a in present for a in alts):
                matched += w
        return matched / total if total else 0.0

    def search(self, query: str, k: int = 10, q_emb: Optional[List[float]] = None) -> List[Hit]:
        original = tokenize(query)
        q_tokens = expand(original)
        q_vec = self._vectorise(q_tokens)
        hits = []
        for c in self.chunks:
            h = Hit(chunk=c)
            h.bm25 = self.bm25(q_tokens, c)
            h.vec = sum(w * c.vec.get(f, 0.0) for f, w in q_vec.items())
            if q_emb is not None and c.emb is not None:
                h.emb = _cosine(q_emb, c.emb)
            h.coverage = self.coverage(original, c)
            hits.append(h)

        rankings = [sorted(hits, key=lambda h: h.bm25, reverse=True), sorted(hits, key=lambda h: h.vec, reverse=True)]
        if q_emb is not None:
            rankings.append(sorted(hits, key=lambda h: h.emb, reverse=True))
        for ranking in rankings:
            for rank, h in enumerate(ranking):
                h.rrf += 1.0 / (60 + rank + 1)
        hits = [h for h in hits if h.bm25 > 0 or h.vec > 0.02]
        hits.sort(key=lambda h: h.rrf, reverse=True)
        return hits[:k]

    def rerank(self, query: str, hits: List[Hit], k: int) -> List[Hit]:
        """Second-stage scoring: coverage + phrase overlap + normalised first-stage signals."""
        if not hits:
            return []
        q = tokenize(query)
        bigrams = set(zip(q, q[1:]))
        max_bm25 = max(h.bm25 for h in hits) or 1.0
        max_vec = max(h.vec for h in hits) or 1.0
        for h in hits:
            ctoks = h.chunk.tokens
            cb = set(zip(ctoks, ctoks[1:]))
            phrase = len(bigrams & cb) / len(bigrams) if bigrams else 0.0
            h.score = 0.5 * h.coverage + 0.2 * phrase + 0.15 * (h.bm25 / max_bm25) + 0.15 * (h.vec / max_vec)
        return sorted(hits, key=lambda h: h.score, reverse=True)[:k]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


_INDEX: Optional[Index] = None
_SIG: Optional[str] = None
_CHECKED = 0.0
_LOCK = threading.RLock()
_REMOTE_CACHE: Dict[str, Tuple[str, object]] = {}
REFRESH_SECONDS = env_int("KNOWLEDGE_REFRESH_SECONDS", 20)
remote_error = ""


def load_chunks() -> List[Chunk]:
    """Bundled documents only (used by scripts/build_embeddings.py)."""
    chunks: List[Chunk] = []
    for path in sorted(DOCS_DIR.glob("*.md")):
        chunks.extend(_chunk_document(path.stem, path.read_text(encoding="utf-8")))
    return chunks


def _cached(name: str, etag: str, loader):
    hit = _REMOTE_CACHE.get(name)
    if hit and hit[0] == etag:
        return hit[1]
    value = loader()
    _REMOTE_CACHE[name] = (etag, value)
    return value


def _fetch_remote(prev_sig: Optional[str]):
    """List the knowledge container; download changed documents only. Returns (signature, docs|None if unchanged)."""
    backend = blobstore.get_backend()
    md_blobs = backend.list("md/")
    sig = hashlib.sha1("|".join(f"{b['name']}:{b['etag']}" for b in md_blobs).encode()).hexdigest()
    if sig == prev_sig:
        return sig, None
    emb_blobs = {b["name"]: b for b in backend.list("emb/")}

    def load(blob: Dict):
        slug = blob["name"][3:-3]
        raw = _cached(blob["name"], blob["etag"], lambda: (backend.get(blob["name"]) or b"").decode("utf-8", "replace"))
        emb: Dict = {}
        eb = emb_blobs.get(f"emb/{slug}.json")
        if eb:
            try:
                emb = _cached(eb["name"], eb["etag"], lambda: json.loads((backend.get(eb["name"]) or b"{}").decode("utf-8")))
            except ValueError:
                emb = {}
        return slug, raw, emb

    wanted = [b for b in md_blobs if b["name"].endswith(".md")]
    with ThreadPoolExecutor(max_workers=8) as pool:
        docs = {slug: (raw, emb) for slug, raw, emb in pool.map(load, wanted) if raw.strip()}
    live = {b["name"] for b in md_blobs} | set(emb_blobs)
    for stale in [n for n in _REMOTE_CACHE if n not in live]:
        _REMOTE_CACHE.pop(stale, None)
    return sig, docs


def _build(remote: Dict[str, Tuple[str, Dict]]) -> Index:
    docs: Dict[str, List[Chunk]] = {}
    for path in sorted(DOCS_DIR.glob("*.md")):
        docs[path.stem] = _chunk_document(path.stem, path.read_text(encoding="utf-8"))
    try:
        stored = json.loads(EMBEDDINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    for slug, (raw, emb) in remote.items():
        chunks = _chunk_document(slug, raw, source="uploaded")
        if chunks:
            docs[slug] = chunks  # an uploaded document replaces a bundled one with the same id
            stored.update(emb)
    return Index([c for d in docs.values() for c in d], stored)


def get_index(force: bool = False) -> Index:
    """Bundled documents + documents uploaded to the knowledge container, refreshed every REFRESH_SECONDS."""
    global _INDEX, _SIG, _CHECKED, remote_error
    with _LOCK:
        now = time.time()
        if _INDEX is not None and not force and now - _CHECKED < REFRESH_SECONDS:
            return _INDEX
        _CHECKED = now
        try:
            sig, remote = _fetch_remote(None if force or _INDEX is None else _SIG)
            remote_error = ""
        except (blobstore.BlobError, OSError, ET.ParseError, ValueError) as exc:
            remote_error = str(exc)[:160]
            if _INDEX is not None:
                return _INDEX
            sig, remote = None, {}
        if remote is None and _INDEX is not None:
            return _INDEX
        _INDEX, _SIG = _build(remote or {}), sig
        return _INDEX


def query_embedding(query: str) -> Optional[List[float]]:
    if not get_index().has_embeddings:
        return None
    vecs = llm.embed([query])
    return vecs[0] if vecs else None
