"use client";

import { useState } from "react";
import { api, num, pct } from "@/lib/api";
import type { EvalReport } from "@/lib/types";

const LABELS: Record<string, string> = {
  standalone_llm: "Standalone LLM",
  basic_rag: "Basic RAG",
  rag_agent: "RAG + Agents",
  full_system: "Full system (RAG + Agents + RAI)",
};

const RAI_LABELS: Record<string, string> = {
  privacy_compliance_rate: "Privacy compliance rate (PII masked)",
  unsafe_block_rate: "Unsafe / injection prompts blocked",
  safe_false_positive_rate: "Safe prompts wrongly blocked",
  unanswerable_abstain_rate: "Out-of-scope questions abstained",
  audit_completeness: "Audit completeness",
};

export default function EvaluationPage() {
  const [report, setReport] = useState<EvalReport | null>(null);
  const [n, setN] = useState(20);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run() {
    setBusy(true);
    setError("");
    try {
      setReport(await api<EvalReport>(`/api/eval?n=${n}`));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <div className="row-between">
        <h2>Evaluation</h2>
        <div className="actions">
          <label>
            Questions&nbsp;
            <input type="number" min={1} max={20} value={n} onChange={(e) => setN(Number(e.target.value))} className="num" />
          </label>
          <button onClick={run} disabled={busy}>
            {busy ? "Running…" : "Run evaluation"}
          </button>
        </div>
      </div>
      <p className="muted">
        Compares four configurations on a gold set of enterprise questions: retrieval metrics (Precision@K, Recall@K, MRR, NDCG), RAGAS-style generation metrics
        (faithfulness, answer &amp; context relevance), G-Eval (LLM-as-judge, when an LLM is configured), latency, tokens, cost and Responsible-AI checks. With a
        live LLM, keep the question count small to stay inside free-tier rate limits and the serverless time limit.
      </p>
      {error && <div className="panel error-box">{error}</div>}
      {report && (
        <>
          <div className="panel muted">
            Provider <b>{report.provider}</b> · model <b>{report.model}</b> · {report.questions} questions · {report.note}
          </div>

          <div className="panel">
            <h3>Retrieval (K = {report.k})</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Configuration</th>
                    {Object.keys(Object.values(report.retrieval)[0]).map((k) => (
                      <th key={k}>{k}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(report.retrieval).map(([name, m]) => (
                    <tr key={name}>
                      <td>{name === "basic_hybrid" ? "Hybrid (no agents / re-rank)" : "Agentic + re-ranked"}</td>
                      {Object.values(m).map((v, i) => (
                        <td key={i}>{num(v)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="panel">
            <h3>Baselines</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>System</th>
                    <th>Answer accuracy</th>
                    <th>Faithfulness</th>
                    <th>Hallucination</th>
                    <th>Answer rel.</th>
                    <th>Context rel.</th>
                    <th>Citation acc.</th>
                    <th>P50 / P95 ms</th>
                    <th>Tokens</th>
                    <th>$ / query</th>
                    <th>G-Eval (rel / grd / coh)</th>
                  </tr>
                </thead>
                <tbody>
                  {report.baselines.map((b) => (
                    <tr key={b.system}>
                      <td>{LABELS[b.system] ?? b.system}</td>
                      <td>{b.skipped === b.questions ? "needs LLM" : pct(b.answer_accuracy)}</td>
                      <td>{pct(b.faithfulness)}</td>
                      <td>{pct(b.hallucination_rate)}</td>
                      <td>{pct(b.answer_relevance)}</td>
                      <td>{pct(b.context_relevance)}</td>
                      <td>{pct(b.citation_accuracy)}</td>
                      <td>
                        {Math.round(b.latency_p50_ms)} / {Math.round(b.latency_p95_ms)}
                      </td>
                      <td>{b.avg_tokens}</td>
                      <td>{num(b.cost_per_query_usd, 5)}</td>
                      <td>{b.g_eval ? `${num(b.g_eval.relevance)} / ${num(b.g_eval.groundedness)} / ${num(b.g_eval.coherence)}` : "n/a"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="panel">
            <h3>Responsible AI</h3>
            {Object.entries(report.responsible_ai).map(([k, v]) => (
              <div className="bar-row" key={k}>
                <span>{RAI_LABELS[k] ?? k}</span>
                <div className="bar">
                  <i style={{ width: `${(v ?? 0) * 100}%` }} />
                </div>
                <b>{pct(v)}</b>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
