"""The agent layer: Query Processing, Planner, Retrieval and Validation agents."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence

from . import retrieval
from .config import TOP_K
from .retrieval import Hit, get_index, tokenize

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
_CITE = re.compile(r"\[(\d+)\]")


# ---------------------------------------------------------------- Query Processing Agent
class QueryProcessingAgent:
    name = "Query Processing Agent"

    _INTENTS = [
        ("smalltalk", r"^(hi|hello|hey|thanks|thank you|good (morning|afternoon|evening))\b[\s!.?]*$"),
        ("troubleshooting", r"\b(error|issue|not working|fails?|failed|cannot|can't|unable|problem|stuck|locked)\b"),
        ("procedure", r"\b(how (do|can|to)|steps?|process|procedure|apply|submit|request|raise)\b"),
        ("comparison", r"\b(difference|compare|versus|vs)\b"),
    ]

    def run(self, query: str, expand: bool = True) -> Dict:
        normalized = re.sub(r"\s+", " ", query).strip()
        intent = "policy_lookup"
        for label, pattern in self._INTENTS:
            if re.search(pattern, normalized, re.I):
                intent = label
                break
        tokens = tokenize(normalized)
        expanded = retrieval.expand(tokens)[len(tokens):] if expand else []
        return {"normalized": normalized, "intent": intent, "tokens": tokens, "expansions": expanded}


# ---------------------------------------------------------------- Planner Agent
class PlannerAgent:
    name = "Planner Agent"

    def run(self, qp: Dict, expand: bool = True) -> Dict:
        text = qp["normalized"]
        sub_queries = [text]
        if expand:
            parts = [p.strip(" ?.") for p in re.split(r"\?|;|,? and (?=what|how|when|who|which|where|can|is|are|do)", text, flags=re.I) if p]
            parts = [p for p in parts if len(tokenize(p)) >= 2]
            if len(parts) > 1:
                sub_queries += parts
        steps = ["retrieve"] + (["rerank"] if expand else []) + ["generate", "validate"]
        return {"sub_queries": sub_queries, "multi_part": len(sub_queries) > 1,
                "top_k": TOP_K + (2 if len(sub_queries) > 1 else 0), "steps": steps}


# ---------------------------------------------------------------- Retrieval Agent
class RetrievalAgent:
    name = "Retrieval Agent"

    def run(self, qp: Dict, plan: Dict, rerank: bool = True, top_k: Optional[int] = None) -> List[Hit]:
        index = get_index()
        k = top_k or plan["top_k"]
        queries = plan["sub_queries"]
        merged: Dict[str, Hit] = {}
        for q in queries:
            q_emb = retrieval.query_embedding(q)
            for hit in index.search(q, 10, q_emb):
                if hit.chunk.id not in merged or hit.rrf > merged[hit.chunk.id].rrf:
                    merged[hit.chunk.id] = hit
        full = qp["tokens"]
        for hit in merged.values():
            hit.coverage = index.coverage(full, hit.chunk)
        pool = sorted(merged.values(), key=lambda h: h.rrf, reverse=True)
        if rerank:
            return index.rerank(qp["normalized"], pool, k)
        for hit in pool:
            hit.score = hit.rrf * 30  # scale RRF into a rough 0-1 range for display
        return pool[:k]


# ---------------------------------------------------------------- Validation Agent
def _content_tokens(text: str) -> List[str]:
    return [t for t in tokenize(_CITE.sub(" ", text)) if len(t) > 1]


def split_sentences(answer: str) -> List[str]:
    return [s.strip() for s in _SENT_SPLIT.split(answer.replace("\n", " ")) if s.strip()]


class ValidationAgent:
    name = "Validation Agent"

    def validate(self, answer: str, hits: Sequence[Hit]) -> Dict:
        """Sentence-level evidence verification (hallucination check) and citation audit."""
        ctx_sets = [set(h.chunk.tokens) for h in hits]
        union = set().union(*ctx_sets) if ctx_sets else set()
        supported = total = 0
        unsupported: List[str] = []
        cite_ok = cite_total = 0
        for sent in split_sentences(answer):
            toks = _content_tokens(sent)
            if not toks:
                continue
            total += 1
            best = max((len(set(toks) & s) / len(toks) for s in ctx_sets), default=0.0)
            joint = len(set(toks) & union) / len(toks)
            support = max(best, joint * 0.95)
            numbers = [t for t in toks if any(ch.isdigit() for ch in t)]
            if any(n not in union for n in numbers):
                support = min(support, 0.3)  # fabricated figure
            if support >= 0.6:
                supported += 1
            else:
                unsupported.append(sent)
            for m in _CITE.findall(sent):
                cite_total += 1
                idx = int(m) - 1
                if 0 <= idx < len(hits):
                    if len(set(toks) & ctx_sets[idx]) / len(toks) >= 0.5:
                        cite_ok += 1
        faithfulness = supported / total if total else 0.0
        citation_accuracy = cite_ok / cite_total if cite_total else 0.0
        return {"faithfulness": round(faithfulness, 3), "citation_accuracy": round(citation_accuracy, 3),
                "sentences": total, "unsupported": unsupported, "citations": cite_total}

    @staticmethod
    def confidence(relevance: float, faithfulness: float, citation_accuracy: float) -> float:
        return round(0.4 * relevance + 0.4 * faithfulness + 0.2 * citation_accuracy, 3)
