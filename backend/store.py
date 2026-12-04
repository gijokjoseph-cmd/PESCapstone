"""Persistence for audit logs, feedback and human-review decisions.

Backends:
  * Azure Table Storage (set AZURE_STORAGE_CONNECTION_STRING) - durable, provisioned by infra/main.bicep
  * Local JSONL files (fallback) - ephemeral on Vercel (/tmp), fine for local development
Records are append-only; the newest record is returned first.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from email.utils import formatdate
from typing import Dict, List, Optional

from .config import data_dir, env

COLLECTIONS = ("audit", "feedback", "review")
_lock = threading.Lock()


class _FileStore:
    name = "local-file"

    def _path(self, coll: str):
        d = data_dir()
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{coll}.jsonl"

    def append(self, coll: str, rec: Dict) -> None:
        with _lock, self._path(coll).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def list(self, coll: str, limit: int) -> List[Dict]:
        path = self._path(coll)
        if not path.exists():
            return []
        with _lock:
            lines = path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in reversed(lines[-limit:]):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out


class _TableStore:
    """Minimal Azure Table Storage client (SharedKeyLite auth, stdlib only)."""
    name = "azure-table"

    def __init__(self, conn: str):
        parts = dict(p.split("=", 1) for p in conn.split(";") if "=" in p)
        self.account = parts["AccountName"]
        self.key = base64.b64decode(parts["AccountKey"])
        suffix = parts.get("EndpointSuffix", "core.windows.net")
        self.base = f"https://{self.account}.table.{suffix}"

    def _request(self, method: str, path: str, query: str = "", body: Optional[Dict] = None):
        date = formatdate(usegmt=True)
        sig = base64.b64encode(hmac.new(self.key, f"{date}\n/{self.account}{path}".encode(), hashlib.sha256).digest()).decode()
        headers = {"x-ms-date": date, "x-ms-version": "2020-12-06", "Authorization": f"SharedKeyLite {self.account}:{sig}",
                   "Accept": "application/json;odata=nometadata", "Content-Type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.base}{path}{query}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}

    def append(self, coll: str, rec: Dict) -> None:
        # Reverse-timestamp RowKey so a plain table scan returns the newest rows first.
        row = f"{10**13 - int(time.time() * 1000):013d}-{uuid.uuid4().hex[:6]}"
        self._request("POST", f"/{coll}", body={"PartitionKey": "p", "RowKey": row,
                                                "data": json.dumps(rec, ensure_ascii=False)})

    def list(self, coll: str, limit: int) -> List[Dict]:
        body = self._request("GET", f"/{coll}()", query=f"?$top={min(limit, 1000)}")
        out = []
        for row in body.get("value", []):
            try:
                out.append(json.loads(row["data"]))
            except (KeyError, ValueError):
                continue
        return out


_store = None


def get_store():
    global _store
    if _store is None:
        conn = env("AZURE_STORAGE_CONNECTION_STRING")
        try:
            _store = _TableStore(conn) if conn else _FileStore()
        except (KeyError, ValueError):
            _store = _FileStore()
    return _store


def append(coll: str, rec: Dict) -> bool:
    """Best-effort write; never lets a storage outage break a user request."""
    try:
        get_store().append(coll, rec)
        return True
    except (OSError, urllib.error.URLError, ValueError):
        return False


def list_records(coll: str, limit: int = 200) -> List[Dict]:
    try:
        return get_store().list(coll, limit)
    except (OSError, urllib.error.URLError, ValueError):
        return []
