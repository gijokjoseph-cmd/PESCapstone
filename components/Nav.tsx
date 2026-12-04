"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api, getAdminToken, setAdminToken } from "@/lib/api";
import type { Health } from "@/lib/types";

const LINKS = [
  { href: "/", label: "Assistant" },
  { href: "/dashboard", label: "Monitoring" },
  { href: "/review", label: "Human review" },
  { href: "/knowledge", label: "Knowledge" },
  { href: "/evaluation", label: "Evaluation" },
];

export default function Nav() {
  const path = usePathname();
  const [health, setHealth] = useState<Health | null>(null);
  const [token, setToken] = useState("");

  useEffect(() => {
    setToken(getAdminToken());
    api<Health>("/api/health").then(setHealth).catch(() => setHealth(null));
  }, []);

  return (
    <header className="nav">
      <div className="brand">
        <span className="logo">EA</span>
        <div>
          <strong>Enterprise Agent Assist</strong>
          <small>RAG · Agents · Responsible AI</small>
        </div>
      </div>
      <nav>
        {LINKS.map((l) => (
          <Link key={l.href} href={l.href} className={path === l.href ? "active" : ""}>
            {l.label}
          </Link>
        ))}
      </nav>
      <div className="nav-right">
        {health ? (
          <span className="pill" title={`${health.documents} documents, ${health.chunks} chunks, store: ${health.store}`}>
            {health.provider === "mock" ? "offline mode" : `${health.provider} · ${health.model}`}
          </span>
        ) : (
          <span className="pill warn">API offline</span>
        )}
        {health?.admin_protected && (
          <input
            className="token"
            type="password"
            placeholder="admin token"
            value={token}
            onChange={(e) => {
              setToken(e.target.value);
              setAdminToken(e.target.value);
              window.dispatchEvent(new Event("eaa-token"));
            }}
          />
        )}
      </div>
    </header>
  );
}
