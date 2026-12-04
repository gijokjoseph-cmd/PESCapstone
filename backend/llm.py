"""Provider-agnostic LLM client (stdlib only; works with any OpenAI-compatible API).

Free / low-cost providers supported out of the box:
  gemini      Google AI Studio free tier      (GEMINI_API_KEY)
  groq        Groq free tier                  (GROQ_API_KEY)
  github      GitHub Models free tier         (GITHUB_TOKEN)
  openrouter  OpenRouter ':free' models       (OPENROUTER_API_KEY)
  azure_openai Azure OpenAI (your subscription) (AZURE_OPENAI_ENDPOINT/KEY/DEPLOYMENT)
  mock        No API key: extractive, fully offline answers
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Dict, List, Optional

from .config import env, env_float


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    latency_ms: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


_PROVIDERS: Dict[str, Dict] = {
    "gemini": {"base": "https://generativelanguage.googleapis.com/v1beta/openai", "key": "GEMINI_API_KEY",
               "model": "gemini-2.0-flash", "embed": "gemini-embedding-001", "price": (0.0, 0.0)},
    "groq": {"base": "https://api.groq.com/openai/v1", "key": "GROQ_API_KEY",
             "model": "llama-3.1-8b-instant", "embed": "", "price": (0.0, 0.0)},
    "github": {"base": "https://models.github.ai/inference", "key": "GITHUB_TOKEN",
               "model": "openai/gpt-4o-mini", "embed": "openai/text-embedding-3-small", "price": (0.0, 0.0)},
    "openrouter": {"base": "https://openrouter.ai/api/v1", "key": "OPENROUTER_API_KEY",
                   "model": "meta-llama/llama-3.3-70b-instruct:free", "embed": "", "price": (0.0, 0.0)},
    "azure_openai": {"base": "", "key": "AZURE_OPENAI_API_KEY", "model": "", "embed": "", "price": (0.40, 1.60)},
}


def provider_name() -> str:
    explicit = env("LLM_PROVIDER").lower()
    if explicit == "mock":
        return "mock"
    if explicit in _PROVIDERS and env(_PROVIDERS[explicit]["key"]):
        return explicit
    for name in ("gemini", "groq", "github", "openrouter", "azure_openai"):
        if env(_PROVIDERS[name]["key"]) and (name != "azure_openai" or env("AZURE_OPENAI_ENDPOINT")):
            return name
    return "mock"


def model_name() -> str:
    name = provider_name()
    if name == "mock":
        return "extractive-mock"
    if name == "azure_openai":
        return env("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    return env("LLM_MODEL") or _PROVIDERS[name]["model"]


def prices() -> tuple:
    """USD per 1M (input, output) tokens. Override with LLM_PRICE_IN / LLM_PRICE_OUT."""
    base = _PROVIDERS.get(provider_name(), {}).get("price", (0.0, 0.0))
    return env_float("LLM_PRICE_IN", base[0]), env_float("LLM_PRICE_OUT", base[1])


def cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    p_in, p_out = prices()
    return (prompt_tokens * p_in + completion_tokens * p_out) / 1_000_000


def _post(url: str, headers: Dict[str, str], payload: Dict, timeout: float = 25.0, attempts: int = 2,
          max_wait: float = 1.5) -> Dict:
    data = json.dumps(payload).encode("utf-8")
    last: Optional[Exception] = None
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "ignore")[:300]
            last = LLMError(f"HTTP {exc.code}: {detail}")
            if exc.code == 429 and attempt < attempts - 1:
                try:
                    wait = float(exc.headers.get("Retry-After", ""))
                except (TypeError, ValueError):
                    wait = max_wait
                time.sleep(min(max(wait, 1.0), 60.0) if attempts > 2 else max_wait)
                continue
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = LLMError(str(exc))
            break
    raise last or LLMError("unknown error")


def _endpoint(path: str, model: str) -> tuple:
    name = provider_name()
    if name == "azure_openai":
        base = env("AZURE_OPENAI_ENDPOINT").rstrip("/")
        version = env("AZURE_OPENAI_API_VERSION", "2024-10-21")
        deployment = model or env("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
        return f"{base}/openai/deployments/{deployment}/{path}?api-version={version}", {"api-key": env("AZURE_OPENAI_API_KEY")}
    cfg = _PROVIDERS[name]
    return f"{cfg['base']}/{path}", {"Authorization": f"Bearer {env(cfg['key'])}"}


def chat(messages: List[Dict[str, str]], temperature: float = 0.1, max_tokens: int = 600,
         model: Optional[str] = None) -> LLMResult:
    if provider_name() == "mock":
        raise LLMError("no LLM provider configured")
    model = model or model_name()
    url, headers = _endpoint("chat/completions", model)
    started = time.perf_counter()
    body = _post(url, headers, {"model": model, "messages": messages,
                                "temperature": temperature, "max_tokens": max_tokens})
    try:
        text = body["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"unexpected response: {str(body)[:200]}") from exc
    usage = body.get("usage") or {}
    return LLMResult(text=text, prompt_tokens=int(usage.get("prompt_tokens", 0)),
                     completion_tokens=int(usage.get("completion_tokens", 0)), model=model,
                     latency_ms=(time.perf_counter() - started) * 1000)


def embed(texts: List[str]) -> Optional[List[List[float]]]:
    """Optional dense embeddings (EMBEDDINGS_ENABLED=true). Returns None if unavailable."""
    if env("EMBEDDINGS_ENABLED").lower() != "true" or provider_name() == "mock":
        return None
    name = provider_name()
    model = env("EMBEDDING_MODEL") or _PROVIDERS[name]["embed"] or env("AZURE_OPENAI_EMBEDDING_DEPLOYMENT")
    if not model:
        return None
    url, headers = _endpoint("embeddings", model)
    try:
        vectors: List[List[float]] = []
        for i in range(0, len(texts), 50):
            # Large documents hit the per-minute token quota (429); wait out Retry-After instead of dropping all vectors.
            body = _post(url, headers, {"model": model, "input": texts[i:i + 50]}, timeout=40, attempts=6)
            vectors.extend(item["embedding"] for item in sorted(body["data"], key=lambda d: d["index"]))
        return vectors
    except (LLMError, KeyError, TypeError):
        return None
