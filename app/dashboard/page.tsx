"use client";

import { useCallback, useEffect, useState } from "react";
import { api, num, pct } from "@/lib/api";
import type { AuditRecord, Metrics } from "@/lib/types";

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="stat" title={hint}>
      <small>{label}</small>
      <strong>{value}</strong>
    </div>
  );
}

function Bars({ title, data }: { title: string; data: Record<string, number> }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...entries.map((e) => e[1]));
  return (
    <div className="panel">
      <h3>{title}</h3>
      {entries.length === 0 && <p className="muted">No data yet.</p>}
      {entries.map(([k, v]) => (
        <div className="bar-row" key={k}>
          <span>{k}</span>
          <div className="bar">
            <i style={{ width: `${(v / max) * 100}%` }} />
          </div>
          <b>{v}</b>
        </div>
      ))}
    </div>
  );
}

export default function Dashboard() {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [records, setRecords] = useState<AuditRecord[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [m, a] = await Promise.all([api<Metrics>("/api/metrics"), api<{ records: AuditRecord[] }>("/api/audit?limit=25")]);
      setMetrics(m);
      setRecords(a.records);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    load();
    window.addEventListener("eaa-token", load);
    return () => window.removeEventListener("eaa-token", load);
  }, [load]);

  if (error) return <div className="panel error-box">{error}</div>;
  if (!metrics) return <div className="panel">Loading…</div>;

  return (
    <div className="stack">
      <div className="row-between">
        <h2>Monitoring &amp; audit</h2>
        <button className="secondary" onClick={load}>
          Refresh
        </button>
      </div>
      <div className="stats">
        <Stat label="Queries" value={String(metrics.queries)} />
        <Stat label="Latency P50 / P95" value={`${Math.round(metrics.latency_p50_ms)} / ${Math.round(metrics.latency_p95_ms)} ms`} />
        <Stat label="Avg confidence" value={pct(metrics.avg_confidence)} />
        <Stat label="Avg faithfulness" value={pct(metrics.avg_faithfulness)} hint="Share of answer sentences supported by retrieved evidence" />
        <Stat label="Abstain rate" value={pct(metrics.abstain_rate)} />
        <Stat label="Blocked rate" value={pct(metrics.blocked_rate)} />
        <Stat label="Queries with PII" value={String(metrics.pii_queries)} hint="All masked before processing and logging" />
        <Stat label="Avg tokens / query" value={String(metrics.avg_tokens)} />
        <Stat label="Cost / query" value={`$${num(metrics.cost_per_query_usd, 5)}`} />
        <Stat label="Audit completeness" value={pct(metrics.audit_completeness)} />
        <Stat label="User satisfaction" value={pct(metrics.feedback.satisfaction)} hint={`${metrics.feedback.up} up / ${metrics.feedback.down} down`} />
        <Stat label="Total cost" value={`$${num(metrics.total_cost_usd, 4)}`} />
      </div>
      <div className="grid3">
        <Bars title="Decisions" data={metrics.decisions} />
        <Bars title="Intents" data={metrics.intents} />
        <Bars title="PII types masked" data={metrics.pii_types} />
      </div>
      <div className="panel">
        <h3>Recent audit log</h3>
        <p className="muted">Queries are stored masked. Records are retained per the data privacy policy (90 days).</p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Query (masked)</th>
                <th>Decision</th>
                <th>Conf.</th>
                <th>Faith.</th>
                <th>Latency</th>
                <th>PII</th>
              </tr>
            </thead>
            <tbody>
              {records.map((r) => (
                <tr key={r.id}>
                  <td>{new Date(r.ts).toLocaleTimeString()}</td>
                  <td>{r.query}</td>
                  <td>
                    <span className={`badge ${r.decision === "answer" ? "good" : "low"}`}>{r.decision}</span>
                  </td>
                  <td>{pct(r.confidence)}</td>
                  <td>{pct(r.faithfulness)}</td>
                  <td>{Math.round(r.latency_ms)} ms</td>
                  <td>{Object.keys(r.pii_entities).join(", ") || "-"}</td>
                </tr>
              ))}
              {records.length === 0 && (
                <tr>
                  <td colSpan={7} className="muted">
                    No queries yet. Ask something on the Assistant page.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
