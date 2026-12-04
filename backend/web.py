"""HTTP plumbing shared by Vercel serverless functions (api/*.py) and the local dev server."""
from __future__ import annotations

import hmac
import json
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler
from typing import Callable, Deque, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import blobstore, evaluation, knowledge, llm, metrics, pipeline, retrieval, store
from .config import MAX_QUERY_CHARS, ON_VERCEL, RATE_LIMIT_PER_MIN, env

Response = Tuple[int, Dict]
_hits: Dict[str, Deque[float]] = defaultdict(deque)
MAX_BODY = 4_600_000


class Request:
    def __init__(self, method: str, query: Dict[str, str], body: Dict, headers: Dict[str, str], client: str,
                 raw: bytes = b""):
        self.method, self.query, self.body, self.headers, self.client, self.raw = method, query, body, headers, client, raw


def _rate_limited(client: str) -> bool:
    """Best-effort per-instance limiter protecting the free LLM quota."""
    now = time.time()
    window = _hits[client]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= RATE_LIMIT_PER_MIN:
        return True
    window.append(now)
    return False


def _admin_ok(req: Request) -> bool:
    token = env("ADMIN_TOKEN")
    if not token:
        return not ON_VERCEL  # open for local development, closed by default on a public deployment
    return hmac.compare_digest(req.headers.get("x-admin-token", ""), token)


def health(req: Request) -> Response:
    index = retrieval.get_index()
    return 200, {"status": "ok", "provider": llm.provider_name(), "model": llm.model_name(),
                 "documents": len({c.doc_id for c in index.chunks}), "chunks": index.n,
                 "embeddings": index.has_embeddings, "embedded_chunks": index.embedded,
                 "store": store.get_store().name, "knowledge_store": blobstore.get_backend().name,
                 "admin_protected": bool(env("ADMIN_TOKEN"))}


def chat(req: Request) -> Response:
    if req.method != "POST":
        return 405, {"error": "POST required"}
    query = str(req.body.get("query", "")).strip()
    if not query:
        return 400, {"error": "query is required"}
    if len(query) > MAX_QUERY_CHARS:
        return 400, {"error": f"query exceeds {MAX_QUERY_CHARS} characters"}
    if _rate_limited(req.client):
        return 429, {"error": "rate limit exceeded, try again in a minute"}
    return 200, pipeline.run(query, client_id=req.client)


def audit(req: Request) -> Response:
    if not _admin_ok(req):
        return 401, {"error": "admin token required"}
    limit = int(req.query.get("limit", "50"))
    return 200, {"records": store.list_records("audit", min(limit, 500))}


def metrics_route(req: Request) -> Response:
    if not _admin_ok(req):
        return 401, {"error": "admin token required"}
    return 200, metrics.summarise(store.list_records("audit", 1000), store.list_records("feedback", 1000),
                                  store.list_records("review", 1000))


def feedback(req: Request) -> Response:
    if req.method != "POST":
        return 405, {"error": "POST required"}
    rating = req.body.get("rating")
    if rating not in ("up", "down") or not req.body.get("audit_id"):
        return 400, {"error": "audit_id and rating ('up'|'down') are required"}
    if _rate_limited(req.client):
        return 429, {"error": "rate limit exceeded"}
    rec = {"audit_id": str(req.body["audit_id"])[:32], "rating": rating, "comment": str(req.body.get("comment", ""))[:500],
           "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    return 200, {"saved": store.append("feedback", rec)}


def review(req: Request) -> Response:
    if not _admin_ok(req):
        return 401, {"error": "admin token required"}
    if req.method == "POST":
        decision = req.body.get("decision")
        if decision not in ("approved", "rejected", "corrected") or not req.body.get("audit_id"):
            return 400, {"error": "audit_id and decision (approved|rejected|corrected) are required"}
        rec = {"audit_id": str(req.body["audit_id"])[:32], "decision": decision,
               "correction": str(req.body.get("correction", ""))[:2000], "reviewer": str(req.body.get("reviewer", "reviewer"))[:60],
               "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        return 200, {"saved": store.append("review", rec)}
    audits = store.list_records("audit", 500)
    reviewed = {r["audit_id"]: r for r in reversed(store.list_records("review", 1000))}
    thumbs_down = {f["audit_id"] for f in store.list_records("feedback", 1000) if f.get("rating") == "down"}
    queue = []
    for a in audits:
        if a.get("id") is None or a["id"] in reviewed:
            continue
        decision = a.get("decision")
        reasons = [r for r, hit in (("abstained", decision == "abstain"), ("blocked", decision == "blocked"),
                                    ("low_confidence", decision == "answer" and a.get("needs_review")),
                                    ("negative_feedback", a["id"] in thumbs_down)) if hit]
        if reasons:
            queue.append({**a, "reasons": reasons})
    return 200, {"queue": queue, "reviewed": list(reviewed.values())[:50]}


def evaluate(req: Request) -> Response:
    if not _admin_ok(req):
        return 401, {"error": "admin token required"}
    n = req.query.get("n") or req.body.get("n")
    return 200, evaluation.run_eval(int(n) if n else None)


def docs(req: Request) -> Response:
    if not _admin_ok(req):
        return 401, {"error": "admin token required" if env("ADMIN_TOKEN") else
                     "set the ADMIN_TOKEN environment variable to enable document management"}
    action = req.query.get("action", "")
    try:
        if req.method == "GET":
            if req.query.get("id"):
                return 200, knowledge.get_document(req.query["id"])
            return 200, knowledge.list_documents()
        if req.method != "POST":
            return 405, {"error": "GET or POST required"}
        if action == "upload":
            filename = req.query.get("filename", "").strip()
            if not filename or not req.raw:
                return 400, {"error": "filename and a file body are required"}
            return 200, knowledge.ingest(filename, req.raw, req.query.get("title", ""), req.query.get("category", ""))
        if action == "update":
            return 200, knowledge.update_document(str(req.body.get("id", "")), str(req.body.get("markdown", "")))
        if action == "delete":
            return 200, knowledge.delete_document(str(req.body.get("id", "")))
        if action == "reindex":
            return 200, knowledge.reindex()
        return 400, {"error": "unknown action"}
    except knowledge.KnowledgeError as exc:
        return exc.status, {"error": str(exc)}


ROUTES: Dict[str, Callable[[Request], Response]] = {
    "health": health, "chat": chat, "audit": audit, "metrics": metrics_route,
    "feedback": feedback, "review": review, "eval": evaluate, "docs": docs,
}


class BaseHandler(BaseHTTPRequestHandler):
    route = ""

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        body: Dict = {}
        raw = b""
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY:
            return self._send(413, {"error": "file too large"})
        if length:
            data = self.rfile.read(length)
            if "application/json" in (self.headers.get("content-type") or "").lower():
                try:
                    body = json.loads(data[:200_000] or b"{}")
                except ValueError:
                    return self._send(400, {"error": "invalid JSON"})
            else:
                raw = data
        headers = {k.lower(): v for k, v in self.headers.items()}
        client = (headers.get("x-forwarded-for", "") or self.client_address[0]).split(",")[0].strip()
        try:
            status, payload = ROUTES[self.route](Request(method, query, body, headers, client, raw))
        except Exception as exc:  # surface a clean 500 rather than a stack trace
            status, payload = 500, {"error": "internal error", "detail": type(exc).__name__}
        self._send(status, payload)

    def _send(self, status: int, payload: Dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def log_message(self, format: str, *args) -> None:  # keep function logs quiet
        pass
