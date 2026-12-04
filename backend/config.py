"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "data" / "docs"
EVAL_FILE = ROOT / "data" / "eval" / "eval_set.json"
EMBEDDINGS_FILE = ROOT / "data" / "embeddings.json"

ON_VERCEL = bool(os.environ.get("VERCEL"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_float(name: str, default: float) -> float:
    try:
        return float(env(name, str(default)))
    except ValueError:
        return default


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


def data_dir() -> Path:
    """Writable directory for the local fallback store (ephemeral on Vercel)."""
    custom = env("DATA_DIR")
    if custom:
        return Path(custom)
    return Path("/tmp/eaa") if ON_VERCEL else ROOT / ".data"


# Responsible-AI thresholds
MIN_RETRIEVAL_RELEVANCE = env_float("MIN_RETRIEVAL_RELEVANCE", 0.30)
MIN_FAITHFULNESS = env_float("MIN_FAITHFULNESS", 0.60)
MIN_CONFIDENCE = env_float("MIN_CONFIDENCE", 0.50)
REVIEW_CONFIDENCE = env_float("REVIEW_CONFIDENCE", 0.70)
MAX_QUERY_CHARS = env_int("MAX_QUERY_CHARS", 1000)
RATE_LIMIT_PER_MIN = env_int("RATE_LIMIT_PER_MIN", 20)
TOP_K = env_int("TOP_K", 4)
