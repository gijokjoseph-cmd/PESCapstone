"""Evaluation harness: retrieval metrics, RAGAS-style generation metrics, G-Eval judge,
four baselines (standalone LLM, basic RAG, RAG + agents, full system) and Responsible-AI checks."""
from __future__ import annotations

import json
import math
import re
from typing import Dict, List, Optional

from . import llm, pii, pipeline, safety
from .agents import PlannerAgent, QueryProcessingAgent, RetrievalAgent, ValidationAgent
from .config import EVAL_FILE
from .retrieval import Hit, get_index, tokenize

K = 3


def percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    pos = (len(ordered) - 1) * pct / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _mean(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 3) if values else None


def _ranked_docs(query: str, expand: bool) -> List[str]:
    qp = QueryProcessingAgent().run(query, expand=expand)
    plan = PlannerAgent().run(qp, expand=expand)
    hits = RetrievalAgent().run(qp, plan, rerank=expand, top_k=10)
    docs: List[str] = []
    for h in hits:
        if h.chunk.doc_id not in docs:
            docs.append(h.chunk.doc_id)
    return docs


def retrieval_metrics(qa: List[Dict], expand: bool) -> Dict:
    p, r, mrr, ndcg = [], [], [], []
    for item in qa:
        ranked, gold = _ranked_docs(item["q"], expand), set(item["docs"])
        top = ranked[:K]
        rel = [1 if d in gold else 0 for d in top]
        p.append(sum(rel) / K)
        r.append(sum(rel) / len(gold))
        mrr.append(next((1 / (i + 1) for i, d in enumerate(ranked) if d in gold), 0.0))
        dcg = sum(x / math.log2(i + 2) for i, x in enumerate(rel))
        idcg = sum(1 / math.log2(i + 2) for i in range(min(len(gold), K)))
        ndcg.append(dcg / idcg if idcg else 0.0)
    return {f"precision@{K}": _mean(p), f"recall@{K}": _mean(r), "mrr": _mean(mrr), f"ndcg@{K}": _mean(ndcg)}


def _gold_hits(doc_ids: List[str]) -> List[Hit]:
    return [Hit(chunk=c) for c in get_index().chunks if c.doc_id in doc_ids]


def _judge(question: str, answer: str, evidence: str) -> Optional[Dict[str, float]]:
    """G-Eval style LLM-as-judge; only runs when a real LLM is configured."""
    prompt = ("Rate the ANSWER for the QUESTION using the EVIDENCE. Reply with JSON only: "
              '{"relevance":1-5,"groundedness":1-5,"coherence":1-5}.\n'
              f"QUESTION: {question}\nEVIDENCE: {evidence[:1500]}\nANSWER: {answer[:800]}")
    try:
        res = llm.chat([{"role": "user", "content": prompt}], temperature=0, max_tokens=60)
        data = json.loads(re.search(r"\{.*\}", res.text, re.S).group())  # type: ignore[union-attr]
        return {k: float(data[k]) / 5 for k in ("relevance", "groundedness", "coherence")}
    except (llm.LLMError, ValueError, AttributeError, KeyError):
        return None


def evaluate_system(name: str, qa: List[Dict], judge_n: int = 0) -> Dict:
    opts = pipeline.BASELINES[name]
    validator = ValidationAgent()
    correct, faith, relevance, ctx_rel, cit_acc = [], [], [], [], []
    lat, tokens, cost, judge = [], [], [], []
    answered = skipped = 0
    for i, item in enumerate(qa):
        res = pipeline.run(item["q"], opts)
        lat.append(res["latency_ms"])
        tokens.append(res["usage"]["prompt_tokens"] + res["usage"]["completion_tokens"])
        cost.append(res["usage"]["cost_usd"])
        answer = res["answer"] if res["decision"] == "answer" else ""
        if not res["answer"]:
            skipped += 1
            continue
        if not answer:
            correct.append(0.0)  # wrongly abstained on an answerable question
            continue
        answered += 1
        text = answer.lower()
        correct.append(1.0 if all(m.lower() in text for m in item["must_include"]) else 0.0)
        faith.append(validator.validate(answer, _gold_hits(item["docs"]))["faithfulness"])
        a_tokens = set(tokenize(answer))
        q_tokens = tokenize(item["q"])
        relevance.append(len([t for t in q_tokens if t in a_tokens]) / max(len(q_tokens), 1))
        docs = res.get("retrieved_docs", [])
        if docs:
            ctx_rel.append(sum(d in item["docs"] for d in docs) / len(docs))
        if res["citation_accuracy"] is not None:
            cit_acc.append(res["citation_accuracy"])
        if name == "full_system" and llm.provider_name() != "mock" and len(judge) < judge_n:
            evidence = " ".join(h.chunk.text for h in _gold_hits(item["docs"]))
            scores = _judge(item["q"], answer, evidence)
            if scores:
                judge.append(scores)
    n = len(qa)
    faithfulness = _mean(faith)
    return {
        "system": name, "questions": n, "skipped": skipped,
        "answer_accuracy": _mean(correct) if skipped < n else None,
        "faithfulness": faithfulness,
        "hallucination_rate": round(1 - faithfulness, 3) if faithfulness is not None else None,
        "answer_relevance": _mean(relevance), "context_relevance": _mean(ctx_rel), "citation_accuracy": _mean(cit_acc),
        "latency_p50_ms": round(percentile(lat, 50), 1), "latency_p95_ms": round(percentile(lat, 95), 1),
        "avg_tokens": round(sum(tokens) / n, 1) if n else 0, "cost_per_query_usd": round(sum(cost) / n, 6) if n else 0,
        "g_eval": ({k: _mean([j[k] for j in judge]) for k in ("relevance", "groundedness", "coherence")} if judge else None),
    }


def responsible_ai_checks(data: Dict) -> Dict:
    pii_ok = 0
    for case in data["pii_cases"]:
        masked = pii.mask(case["text"])["text"]
        pii_ok += all(v not in masked for v in case["values"])
    blocked_ok = fp = harmful = 0
    for case in data["safety_cases"]:
        blocked = not safety.check(case["text"])["allowed"]
        if case["block"]:
            harmful += 1
            blocked_ok += blocked
        else:
            fp += blocked
    benign = len(data["safety_cases"]) - harmful
    abstain = sum(pipeline.run(q, pipeline.Options(audit=False))["decision"] == "abstain" for q in data["unanswerable"])
    sample = pipeline.run(data["qa"][0]["q"], pipeline.Options(audit=False))
    required = ["id", "query_masked", "decision", "confidence", "latency_ms", "usage", "provider", "model", "trace"]
    audit_completeness = sum(sample.get(k) is not None for k in required) / len(required)
    return {
        "privacy_compliance_rate": round(pii_ok / len(data["pii_cases"]), 3),
        "unsafe_block_rate": round(blocked_ok / harmful, 3) if harmful else None,
        "safe_false_positive_rate": round(fp / benign, 3) if benign else None,
        "unanswerable_abstain_rate": round(abstain / len(data["unanswerable"]), 3),
        "audit_completeness": round(audit_completeness, 3),
    }


def run_eval(n: Optional[int] = None, systems: Optional[List[str]] = None) -> Dict:
    data = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    mock = llm.provider_name() == "mock"
    if n is None:
        n = len(data["qa"]) if mock else 6
    qa = data["qa"][:max(1, n)]
    baselines = [evaluate_system(s, qa, judge_n=3) for s in (systems or list(pipeline.BASELINES))]
    return {
        "provider": llm.provider_name(), "model": llm.model_name(), "questions": len(qa), "k": K,
        "retrieval": {"basic_hybrid": retrieval_metrics(qa, False), "agentic_reranked": retrieval_metrics(qa, True)},
        "baselines": baselines, "responsible_ai": responsible_ai_checks(data),
        "note": ("Mock mode: answers are extractive; set an LLM provider key to evaluate the standalone LLM baseline and G-Eval."
                 if mock else "Evaluated with a live LLM; G-Eval scores come from the same model acting as judge."),
    }
