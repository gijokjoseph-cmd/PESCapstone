"""Lightweight PII detection and masking (Presidio-style recognisers, regex based).

Full Presidio + spaCy exceeds Vercel's function size limit, so this module implements
the same detect -> mask contract with pattern recognisers and checksum validation.
"""
from __future__ import annotations

import re
from typing import Dict, List, Tuple


def _luhn(number: str) -> bool:
    digits = [int(c) for c in re.sub(r"\D", "", number)]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# (entity, regex, optional validator) in priority order; earlier matches win on overlap.
_RECOGNISERS = [
    ("API_KEY", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|gsk_[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,}|AIza[0-9A-Za-z_-]{30,})\b"), None),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), None),
    ("CREDIT_CARD", re.compile(r"(?<![\d])(?:\d[ -]?){12,18}\d(?![\d])"), _luhn),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), None),
    ("IN_PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), None),
    ("IN_AADHAAR", re.compile(r"(?<!\d)\d{4}[ -]\d{4}[ -]\d{4}(?!\d)"), None),
    ("US_SSN", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"), None),
    ("IP_ADDRESS", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), None),
    ("PHONE", re.compile(r"(?<![\w.])(?:\+\d{1,3}[ -]?)?(?:\(?\d{2,5}\)?[ -]?)?\d{3,5}[ -]?\d{4,5}(?![\w])"), lambda s: 10 <= len(re.sub(r"\D", "", s)) <= 13),
]


def detect(text: str) -> List[Tuple[int, int, str]]:
    spans: List[Tuple[int, int, str]] = []
    for entity, pattern, validator in _RECOGNISERS:
        for m in pattern.finditer(text):
            if validator and not validator(m.group()):
                continue
            if any(m.start() < e and s < m.end() for s, e, _ in spans):
                continue
            spans.append((m.start(), m.end(), entity))
    return sorted(spans)


def mask(text: str) -> Dict:
    """Return {"text": masked_text, "entities": {TYPE: count}, "found": bool}."""
    spans = detect(text)
    out, last = [], 0
    counts: Dict[str, int] = {}
    for start, end, entity in spans:
        out.append(text[last:start])
        out.append(f"[{entity}]")
        counts[entity] = counts.get(entity, 0) + 1
        last = end
    out.append(text[last:])
    return {"text": "".join(out), "entities": counts, "found": bool(spans)}
