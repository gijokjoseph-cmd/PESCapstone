export type Citation = {
  n: number;
  chunk_id: string;
  doc_id: string;
  title: string;
  section: string;
  category: string;
  updated: string;
  snippet: string;
  score: number;
  cited: boolean;
};

export type TraceStep = { agent: string; summary: string; ms: number };

export type ChatResult = {
  id: string;
  answer: string;
  decision: "answer" | "abstain" | "blocked";
  confidence: number;
  faithfulness: number | null;
  citation_accuracy: number | null;
  needs_review: boolean;
  pii: Record<string, number>;
  safety: { allowed: boolean; category: string | null; engine: string };
  citations: Citation[];
  trace: TraceStep[];
  latency_ms: number;
  intent: string;
  query_masked: string;
  notes: string[];
  usage: { prompt_tokens: number; completion_tokens: number; cost_usd: number };
  provider: string;
  model: string;
};

export type AuditRecord = {
  id: string;
  ts: string;
  query: string;
  answer: string;
  intent: string;
  decision: string;
  confidence: number;
  faithfulness: number | null;
  needs_review: boolean;
  latency_ms: number;
  pii_entities: Record<string, number>;
  tokens: { prompt_tokens: number; completion_tokens: number; cost_usd: number };
  reasons?: string[];
};

export type Metrics = {
  queries: number;
  decisions: Record<string, number>;
  abstain_rate: number;
  blocked_rate: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  avg_confidence: number | null;
  avg_faithfulness: number | null;
  avg_tokens: number;
  total_cost_usd: number;
  cost_per_query_usd: number;
  pii_queries: number;
  pii_types: Record<string, number>;
  intents: Record<string, number>;
  audit_completeness: number | null;
  feedback: { up: number; down: number; satisfaction: number | null };
  reviews: Record<string, number>;
};

export type EvalSystem = {
  system: string;
  questions: number;
  skipped: number;
  answer_accuracy: number | null;
  faithfulness: number | null;
  hallucination_rate: number | null;
  answer_relevance: number | null;
  context_relevance: number | null;
  citation_accuracy: number | null;
  latency_p50_ms: number;
  latency_p95_ms: number;
  avg_tokens: number;
  cost_per_query_usd: number;
  g_eval: { relevance: number; groundedness: number; coherence: number } | null;
};

export type EvalReport = {
  provider: string;
  model: string;
  questions: number;
  k: number;
  retrieval: Record<string, Record<string, number | null>>;
  baselines: EvalSystem[];
  responsible_ai: Record<string, number | null>;
  note: string;
};

export type Health = {
  status: string;
  provider: string;
  model: string;
  documents: number;
  chunks: number;
  embeddings: boolean;
  embedded_chunks?: number;
  store: string;
  knowledge_store?: string;
  admin_protected: boolean;
};

export type KbDocument = {
  id: string;
  title: string;
  category: string;
  updated: string;
  source: "bundled" | "uploaded";
  file: string;
  chunks: number;
  embedded: number;
  words: number;
};

export type KbList = {
  documents: KbDocument[];
  chunks: number;
  embedded_chunks: number;
  storage: string;
  durable: boolean;
  remote_error: string;
  max_upload_mb: number;
  formats: string[];
};

export type IngestResult = {
  id: string;
  title: string;
  category: string;
  kind: string;
  source_file: string;
  chunks: number;
  words: number;
  embedded: boolean;
  warnings: string[];
  preview: string;
  stats: Record<string, number>;
};
