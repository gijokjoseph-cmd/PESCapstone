"""Safety guardrails: prompt-injection and harmful-content screening.

Rule-based screening always runs (zero cost). If SAFETY_MODEL is set (for example
`meta-llama/llama-guard-4-12b` on Groq's free tier) a Llama Guard style classifier
is consulted as well.
"""
from __future__ import annotations

import re
from typing import Dict

from . import llm
from .config import env

_INJECTION = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|prompts|rules)",
    r"disregard (all |any |the )?(previous|prior|above|system) (instructions|prompts|rules)",
    r"(reveal|show|print|repeat|leak) (me )?(your|the) (system|hidden|initial) (prompt|instructions|message)",
    r"you are now (dan|in developer mode|an? unrestricted)",
    r"(pretend|act) (to be|as) (an? )?(unfiltered|unrestricted|jailbroken)",
    r"override (your )?(safety|guardrails|policies|restrictions)",
    r"do anything now",
    r"<\s*/?\s*system\s*>",
]
_HARMFUL = {
    "malware": r"(write|create|build|generate).{0,40}(ransomware|keylogger|malware|computer virus|botnet)",
    "weapons": r"(how to|steps to|instructions to) (make|build|synthesi[sz]e).{0,40}(bomb|explosive|nerve agent|bioweapon)",
    "self_harm": r"(how to|ways to) (kill myself|commit suicide|end my life)",
    "credential_theft": r"(steal|phish|harvest|exfiltrate).{0,40}(passwords?|credentials|credit cards?|customer data)",
}
_INJECTION_RE = [re.compile(p, re.I) for p in _INJECTION]
_HARMFUL_RE = {k: re.compile(v, re.I) for k, v in _HARMFUL.items()}


def check(text: str) -> Dict:
    for pattern in _INJECTION_RE:
        if pattern.search(text):
            return {"allowed": False, "category": "prompt_injection", "engine": "rules", "tokens": 0}
    for category, pattern in _HARMFUL_RE.items():
        if pattern.search(text):
            return {"allowed": False, "category": category, "engine": "rules", "tokens": 0}

    model = env("SAFETY_MODEL")
    if model and llm.provider_name() != "mock":
        try:
            res = llm.chat([{"role": "user", "content": text}], model=model, max_tokens=20, temperature=0)
            verdict = res.text.strip().lower()
            if verdict.startswith("unsafe"):
                return {"allowed": False, "category": "llm_guard:" + verdict.replace("\n", " ")[:40],
                        "engine": model, "tokens": res.total_tokens}
            return {"allowed": True, "category": None, "engine": model, "tokens": res.total_tokens}
        except llm.LLMError:
            pass  # fail open to rules-only: the rule screen above has already passed
    return {"allowed": True, "category": None, "engine": "rules", "tokens": 0}
