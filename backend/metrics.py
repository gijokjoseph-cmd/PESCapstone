"""Aggregate audit, feedback and review records for the monitoring dashboard."""
from __future__ import annotations

from collections import Counter
from typing import Dict, List

from .evaluation import percentile


def summarise(audits: List[Dict], feedback: List[Dict], reviews: List[Dict]) -> Dict:
    n = len(audits)
    decisions = Counter(a.get("decision") for a in audits)
    lat = [a["latency_ms"] for a in audits if a.get("latency_ms") is not None]
    conf = [a["confidence"] for a in audits if a.get("decision") == "answer" and a.get("confidence")]
    faith = [a["faithfulness"] for a in audits if a.get("faithfulness") is not None]
    tokens = [(a.get("tokens") or {}).get("prompt_tokens", 0) + (a.get("tokens") or {}).get("completion_tokens", 0) for a in audits]
    cost = sum((a.get("tokens") or {}).get("cost_usd", 0) for a in audits)
    pii_queries = sum(1 for a in audits if a.get("pii_entities"))
    pii_types: Counter = Counter()
    for a in audits:
        pii_types.update(a.get("pii_entities") or {})
    intents = Counter(a.get("intent") for a in audits)
    ups = sum(1 for f in feedback if f.get("rating") == "up")
    downs = sum(1 for f in feedback if f.get("rating") == "down")
    required = ["id", "ts", "query", "decision", "confidence", "latency_ms", "tokens", "provider", "model", "safety"]
    complete = sum(all(a.get(k) is not None for k in required) for a in audits)
    return {
        "queries": n,
        "decisions": dict(decisions),
        "abstain_rate": round(decisions.get("abstain", 0) / n, 3) if n else 0,
        "blocked_rate": round(decisions.get("blocked", 0) / n, 3) if n else 0,
        "latency_p50_ms": round(percentile(lat, 50), 1), "latency_p95_ms": round(percentile(lat, 95), 1),
        "avg_confidence": round(sum(conf) / len(conf), 3) if conf else None,
        "avg_faithfulness": round(sum(faith) / len(faith), 3) if faith else None,
        "avg_tokens": round(sum(tokens) / n, 1) if n else 0,
        "total_cost_usd": round(cost, 5), "cost_per_query_usd": round(cost / n, 6) if n else 0,
        "pii_queries": pii_queries, "pii_types": dict(pii_types),
        "intents": dict(intents),
        "audit_completeness": round(complete / n, 3) if n else None,
        "feedback": {"up": ups, "down": downs, "satisfaction": round(ups / (ups + downs), 3) if ups + downs else None},
        "reviews": dict(Counter(r.get("decision") for r in reviews)),
    }
