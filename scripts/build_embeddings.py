"""Pre-compute dense embeddings for every chunk (optional, enables the third retrieval signal).

    set GEMINI_API_KEY=...   (or any provider key; read from .env.local automatically)
    py scripts/build_embeddings.py

Writes data/embeddings.json, which is bundled with the Vercel functions. Without it,
retrieval uses BM25 + TF-IDF vectors only (no API calls needed).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_env = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env.local")
if os.path.exists(_env):
    for _line in open(_env, encoding="utf-8"):
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            if _v.strip():
                os.environ.setdefault(_k.strip(), _v.strip().strip('"'))

from backend import llm  # noqa: E402
from backend.config import EMBEDDINGS_FILE  # noqa: E402
from backend.retrieval import load_chunks  # noqa: E402

os.environ["EMBEDDINGS_ENABLED"] = "true"
chunks = load_chunks()
vectors = llm.embed([f"{c.title} - {c.section}\n{c.text}" for c in chunks])
if not vectors:
    sys.exit("Embedding failed: configure a provider with embeddings support (Gemini, GitHub Models or Azure OpenAI).")
EMBEDDINGS_FILE.write_text(json.dumps({c.id: {"text": c.text, "vec": [round(x, 5) for x in v]}
                                       for c, v in zip(chunks, vectors)}), encoding="utf-8")
print(f"Wrote {len(chunks)} embeddings to {EMBEDDINGS_FILE}")
