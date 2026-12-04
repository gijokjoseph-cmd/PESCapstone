"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, uploadFile } from "@/lib/api";
import type { IngestResult, KbDocument, KbList } from "@/lib/types";

type UploadItem = { name: string; status: "uploading" | "done" | "error"; result?: IngestResult; error?: string };

const CATEGORIES = ["HR", "Finance", "IT Security", "IT Support", "Compliance", "Procurement", "Operations", "General"];

export default function KnowledgePage() {
  const [kb, setKb] = useState<KbList | null>(null);
  const [error, setError] = useState("");
  const [category, setCategory] = useState("General");
  const [title, setTitle] = useState("");
  const [items, setItems] = useState<UploadItem[]>([]);
  const [dragging, setDragging] = useState(false);
  const [editing, setEditing] = useState<{ id: string; editable: boolean; markdown: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      setKb(await api<KbList>("/api/docs"));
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

  async function upload(files: FileList | File[]) {
    const list = Array.from(files);
    if (!list.length) return;
    const limit = (kb?.max_upload_mb ?? 4.4) * 1_000_000;
    const custom = list.length === 1 ? title.trim() : "";
    for (const file of list) {
      setItems((prev) => [{ name: file.name, status: "uploading" }, ...prev]);
      const mark = (patch: Partial<UploadItem>) =>
        setItems((prev) => prev.map((it) => (it.name === file.name && it.status === "uploading" ? { ...it, ...patch } : it)));
      if (file.size > limit) {
        mark({ status: "error", error: `File is larger than ${kb?.max_upload_mb ?? 4.4} MB` });
        continue;
      }
      try {
        const result = await uploadFile<IngestResult>(file, { category, title: custom });
        mark({ status: "done", result });
      } catch (e) {
        mark({ status: "error", error: (e as Error).message });
      }
    }
    setTitle("");
    if (input.current) input.current.value = "";
    load();
  }

  async function open(doc: KbDocument) {
    try {
      const d = await api<{ id: string; editable: boolean; markdown: string }>(`/api/docs?id=${encodeURIComponent(doc.id)}`);
      setEditing(d);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function save() {
    if (!editing) return;
    setBusy(true);
    try {
      await api("/api/docs?action=update", { id: editing.id, markdown: editing.markdown });
      setEditing(null);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(doc: KbDocument) {
    if (!window.confirm(`Delete "${doc.title}" and its stored files? This cannot be undone.`)) return;
    setBusy(true);
    try {
      await api("/api/docs?action=delete", { id: doc.id });
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function reindex() {
    setBusy(true);
    try {
      await api("/api/docs?action=reindex", {});
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (error && !kb) return <div className="panel error-box">{error}</div>;

  return (
    <div className="stack">
      <div className="row-between">
        <h2>Knowledge base</h2>
        <button className="secondary" disabled={busy} onClick={reindex}>
          Reindex now
        </button>
      </div>
      {error && <div className="panel error-box">{error}</div>}

      {kb && (
        <div className="panel muted">
          Storage <b>{kb.storage}</b> · {kb.documents.length} documents · {kb.chunks} chunks · {kb.embedded_chunks} with embeddings. Uploaded files are converted to
          Markdown, chunked, embedded and searchable within seconds; no redeploy needed. Max {kb.max_upload_mb} MB per file.
          {!kb.durable && (
            <div className="notes">Local storage is in use (no Azure connection string): uploads are lost when the server restarts or the function cold-starts.</div>
          )}
          {kb.remote_error && <div className="notes">Storage warning: {kb.remote_error}</div>}
        </div>
      )}

      <div className="panel">
        <h3>Upload documents</h3>
        <div className="upload-fields">
          <label>
            Category
            <select value={category} onChange={(e) => setCategory(e.target.value)}>
              {CATEGORIES.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          <label>
            Title (optional, single file)
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Defaults to the document title / file name" maxLength={120} />
          </label>
        </div>
        <div
          className={`dropzone ${dragging ? "drag" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            upload(e.dataTransfer.files);
          }}
          onClick={() => input.current?.click()}
        >
          <strong>Drop files here or click to browse</strong>
          <span>PDF · Word (.docx) · Excel (.xlsx) · CSV · TXT · Markdown</span>
          <small>Legacy .doc / .xls: open and Save As .docx / .xlsx first. Scanned PDFs need OCR and are not supported.</small>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            accept=".pdf,.docx,.xlsx,.csv,.txt,.md,.doc,.xls"
            onChange={(e) => e.target.files && upload(e.target.files)}
          />
        </div>

        {items.map((it, i) => (
          <div key={i} className={`upload-item ${it.status}`}>
            <div className="row-between">
              <strong>{it.name}</strong>
              {it.status === "uploading" && <span className="badge info">converting &amp; indexing…</span>}
              {it.status === "error" && <span className="badge low">failed</span>}
              {it.status === "done" && <span className="badge good">indexed</span>}
            </div>
            {it.error && <div className="notes">{it.error}</div>}
            {it.result && (
              <>
                <div className="muted">
                  {it.result.title} · {it.result.chunks} chunks · {it.result.words} words · {it.result.embedded ? "embedded" : "no embeddings"} ·{" "}
                  <button className="link" onClick={() => setPreview(preview === it.result!.id + i ? null : it.result!.id + i)}>
                    {preview === it.result.id + i ? "hide" : "show"} converted Markdown
                  </button>
                </div>
                {it.result.warnings.map((w) => (
                  <div className="notes" key={w}>
                    ⚠ {w}
                  </div>
                ))}
                {preview === it.result.id + i && <pre className="md-preview">{it.result.preview}</pre>}
              </>
            )}
          </div>
        ))}
      </div>

      {editing && (
        <div className="panel">
          <div className="row-between">
            <h3>
              {editing.editable ? "Edit" : "View"} · {editing.id}
            </h3>
            <div className="actions">
              {editing.editable && (
                <button disabled={busy} onClick={save}>
                  Save &amp; reindex
                </button>
              )}
              <button className="secondary" onClick={() => setEditing(null)}>
                Close
              </button>
            </div>
          </div>
          {!editing.editable && <p className="muted">Bundled documents are read-only. Upload a file with the same title to override one.</p>}
          <textarea
            className="md-editor"
            value={editing.markdown}
            readOnly={!editing.editable}
            onChange={(e) => setEditing({ ...editing, markdown: e.target.value })}
          />
          {editing.editable && <p className="muted">Sections start with “## Heading”; each section is chunked and embedded separately. Keep the front matter block at the top.</p>}
        </div>
      )}

      <div className="panel">
        <h3>Documents</h3>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Title</th>
                <th>Category</th>
                <th>Source</th>
                <th>File</th>
                <th>Chunks (embedded)</th>
                <th>Updated</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {kb?.documents.map((d) => (
                <tr key={d.id}>
                  <td>
                    <strong>{d.title}</strong>
                    <div className="muted">{d.id}</div>
                  </td>
                  <td>{d.category}</td>
                  <td>
                    <span className={`badge ${d.source === "uploaded" ? "info" : ""}`}>{d.source}</span>
                  </td>
                  <td>{d.file || "-"}</td>
                  <td>
                    {d.chunks} ({d.embedded})
                  </td>
                  <td>{d.updated}</td>
                  <td className="actions">
                    <button className="secondary" onClick={() => open(d)}>
                      {d.source === "uploaded" ? "View / edit" : "View"}
                    </button>
                    {d.source === "uploaded" && (
                      <button className="secondary" disabled={busy} onClick={() => remove(d)}>
                        Delete
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
