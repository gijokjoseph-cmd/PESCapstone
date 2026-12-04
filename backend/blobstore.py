"""Blob storage for the knowledge base: Azure Blob Storage (container `knowledge-base`) or a local folder.

Layout inside the container:
    md/<slug>.md              converted Markdown (what gets indexed)
    original/<slug>/<file>    the uploaded source file
    emb/<slug>.json           pre-computed chunk embeddings
Azure is used when AZURE_STORAGE_CONNECTION_STRING is set; otherwise files live under DATA_DIR/knowledge
(ephemeral on Vercel, fine for local development). Standard library only.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import formatdate
from typing import Dict, List, Optional

from .config import data_dir, env

CONTAINER = env("KNOWLEDGE_CONTAINER", "knowledge-base")
API_VERSION = "2021-08-06"


class BlobError(Exception):
    pass


class FileBackend:
    name = "local-file"
    durable = False

    def _root(self):
        root = data_dir() / "knowledge"
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _path(self, name: str):
        root = self._root().resolve()
        path = (root / name).resolve()
        if root != path and root not in path.parents:
            raise BlobError("invalid blob name")
        return path

    def put(self, name: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, name: str) -> Optional[bytes]:
        path = self._path(name)
        return path.read_bytes() if path.is_file() else None

    def delete(self, name: str) -> None:
        path = self._path(name)
        if path.is_file():
            path.unlink()

    def list(self, prefix: str) -> List[Dict]:
        root = self._root()
        out = []
        for path in root.rglob("*"):
            if path.is_file():
                rel = path.relative_to(root).as_posix()
                if rel.startswith(prefix):
                    st = path.stat()
                    out.append({"name": rel, "etag": f"{st.st_mtime_ns}-{st.st_size}", "size": st.st_size,
                                "modified": st.st_mtime})
        return sorted(out, key=lambda b: b["name"])


class AzureBackend:
    """Azure Blob REST client using SharedKey authorisation."""
    name = "azure-blob"
    durable = True

    def __init__(self, conn: str):
        parts = dict(p.split("=", 1) for p in conn.split(";") if "=" in p)
        self.account = parts["AccountName"]
        self.key = base64.b64decode(parts["AccountKey"])
        suffix = parts.get("EndpointSuffix", "core.windows.net")
        self.base = f"https://{self.account}.blob.{suffix}"

    def _sign(self, method: str, path: str, query: Dict[str, str], headers: Dict[str, str], length: int) -> str:
        canon_headers = "".join(f"{k}:{v}\n" for k, v in sorted(headers.items()) if k.startswith("x-ms-"))
        canon_resource = f"/{self.account}{path}"
        for k in sorted(query):
            canon_resource += f"\n{k}:{query[k]}"
        # SharedKey layout: VERB, Content-Encoding, Content-Language, Content-Length, Content-MD5, Content-Type,
        # Date, If-Modified-Since, If-Match, If-None-Match, If-Unmodified-Since, Range
        string = "\n".join([method, "", "", str(length) if length else "", "", headers.get("Content-Type", ""),
                            "", "", "", "", "", ""]) + "\n" + canon_headers + canon_resource
        digest = hmac.new(self.key, string.encode("utf-8"), hashlib.sha256).digest()
        return base64.b64encode(digest).decode()

    def _request(self, method: str, name: str = "", query: Optional[Dict[str, str]] = None,
                 body: Optional[bytes] = None, content_type: str = "", extra: Optional[Dict[str, str]] = None):
        query = query or {}
        path = f"/{CONTAINER}" + (f"/{urllib.parse.quote(name)}" if name else "")
        headers = {"x-ms-date": formatdate(usegmt=True), "x-ms-version": API_VERSION, **(extra or {})}
        if content_type:
            headers["Content-Type"] = content_type
        sig = self._sign(method, path, query, headers, len(body) if body else 0)
        headers["Authorization"] = f"SharedKey {self.account}:{sig}"
        url = self.base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return 404, b""
            raise BlobError(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'ignore')[:200]}") from exc
        except urllib.error.URLError as exc:
            raise BlobError(str(exc)) from exc

    def put(self, name: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self._request("PUT", name, body=data, content_type=content_type, extra={"x-ms-blob-type": "BlockBlob"})

    def get(self, name: str) -> Optional[bytes]:
        status, body = self._request("GET", name)
        return None if status == 404 else body

    def delete(self, name: str) -> None:
        self._request("DELETE", name)

    def list(self, prefix: str) -> List[Dict]:
        out: List[Dict] = []
        marker = ""
        while True:
            query = {"restype": "container", "comp": "list", "prefix": prefix}
            if marker:
                query["marker"] = marker
            status, body = self._request("GET", query=query)
            if status == 404:
                raise BlobError(f"container '{CONTAINER}' not found")
            root = ET.fromstring(body)
            for blob in root.iter("Blob"):
                props = blob.find("Properties")
                out.append({"name": blob.findtext("Name"), "etag": props.findtext("Etag"),
                            "size": int(props.findtext("Content-Length") or 0),
                            "modified": props.findtext("Last-Modified")})
            marker = root.findtext("NextMarker") or ""
            if not marker:
                return sorted(out, key=lambda b: b["name"])


_backend = None


def get_backend():
    global _backend
    if _backend is None:
        conn = env("AZURE_STORAGE_CONNECTION_STRING")
        try:
            _backend = AzureBackend(conn) if conn else FileBackend()
        except (KeyError, ValueError):
            _backend = FileBackend()
    return _backend
