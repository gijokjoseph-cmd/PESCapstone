"use client";

import { useCallback, useEffect, useState } from "react";
import { api, pct } from "@/lib/api";
import type { AuditRecord } from "@/lib/types";

type Reviewed = { audit_id: string; decision: string; correction: string; ts: string };

function Item({ item, onDone }: { item: AuditRecord; onDone: () => void }) {
  const [correction, setCorrection] = useState("");
  const [busy, setBusy] = useState(false);

  async function decide(decision: "approved" | "rejected" | "corrected") {
    setBusy(true);
    try {
      await api("/api/review", { audit_id: item.id, decision, correction });
      onDone();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="panel review-item">
      <div className="badges">
        {item.reasons?.map((r) => (
          <span key={r} className="badge mid">
            {r.replace("_", " ")}
          </span>
        ))}
        <span className="badge">confidence {pct(item.confidence)}</span>
        <span className="badge muted">{new Date(item.ts).toLocaleString()}</span>
      </div>
      <p>
        <strong>Q:</strong> {item.query}
      </p>
      <p>
        <strong>A:</strong> {item.answer}
      </p>
      <textarea placeholder="Corrected answer / reviewer note (optional)" value={correction} onChange={(e) => setCorrection(e.target.value)} />
      <div className="actions">
        <button disabled={busy} onClick={() => decide("approved")}>
          Approve behaviour
        </button>
        <button disabled={busy} className="secondary" onClick={() => decide("rejected")}>
          Reject
        </button>
        <button disabled={busy || !correction.trim()} className="secondary" onClick={() => decide("corrected")}>
          Submit correction
        </button>
      </div>
    </div>
  );
}

export default function ReviewPage() {
  const [queue, setQueue] = useState<AuditRecord[]>([]);
  const [reviewed, setReviewed] = useState<Reviewed[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await api<{ queue: AuditRecord[]; reviewed: Reviewed[] }>("/api/review");
      setQueue(d.queue);
      setReviewed(d.reviewed);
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

  return (
    <div className="stack">
      <div className="row-between">
        <h2>Human review queue</h2>
        <button className="secondary" onClick={load}>
          Refresh
        </button>
      </div>
      <p className="muted">Abstained, blocked, low-confidence and thumbs-down responses land here for expert verification.</p>
      {queue.length === 0 && <div className="panel">Nothing to review. 🎉</div>}
      {queue.map((q) => (
        <Item key={q.id} item={q} onDone={load} />
      ))}
      {reviewed.length > 0 && (
        <div className="panel">
          <h3>Recently reviewed</h3>
          <div className="table-wrap">
            <table>
              <tbody>
                {reviewed.map((r) => (
                  <tr key={r.audit_id + r.ts}>
                    <td>{r.audit_id}</td>
                    <td>
                      <span className="badge">{r.decision}</span>
                    </td>
                    <td>{r.correction || "-"}</td>
                    <td>{new Date(r.ts).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
