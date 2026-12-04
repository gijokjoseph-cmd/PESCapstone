"""Local development server for the Python API (no Docker, no Vercel CLI needed).

    py scripts/dev_server.py            # http://127.0.0.1:8000/api/health

`npm run dev` starts this together with Next.js; Next proxies /api/* to it.
"""
import os
import sys
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.web import ROUTES, BaseHandler  # noqa: E402


class DevHandler(BaseHandler):
    def _dispatch(self, method: str) -> None:
        name = urlparse(self.path).path.rstrip("/").split("/")[-1]
        if name not in ROUTES:
            return self._send(404, {"error": f"unknown route '{name}'"})
        self.route = name
        super()._dispatch(method)


def load_dotenv() -> None:
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env.local")
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


class DevServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets several servers share one port, so an old process can keep answering.
    allow_reuse_address = False
    daemon_threads = True


if __name__ == "__main__":
    load_dotenv()
    port = int(os.environ.get("API_PORT", "8000"))
    try:
        server = DevServer(("127.0.0.1", port), DevHandler)
    except OSError:
        sys.exit(f"Port {port} is already in use - an older API server is probably still running. Stop it and retry.")
    print(f"API listening on http://127.0.0.1:{port}/api/health")
    server.serve_forever()
