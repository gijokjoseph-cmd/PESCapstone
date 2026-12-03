# Enterprise Agent Assist (POC)

A proof-of-concept of the **Enterprise Agent Assistant** described in the PES University MTech capstone interim report (Group 4): a Retrieval-Augmented, agentic assistant with a Responsible-AI layer, monitoring, human review and an evaluation harness.

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router, TypeScript) → deploys to **Vercel** |
| Backend | **Python** serverless functions in [api/](api) (standard library only, no Docker) |
| LLM | Free / low-cost: Gemini, Groq, GitHub Models or OpenRouter free tiers, or Azure OpenAI. **No key = offline extractive mode** |
| Infrastructure | **Azure Bicep** in [infra/](infra): Storage (Tables), Key Vault, Log Analytics + Application Insights, optional Azure OpenAI |
| Containers | **None.** No Dockerfile, compose file, devcontainer, ACR, Container Apps or AKS anywhere |

## How it maps to the report's five-layer architecture

| Report layer | Implementation |
|---|---|
| Data | Sample policies, SOPs and KB articles in [data/docs/](data/docs) (Markdown with front matter) |
| Retrieval | [backend/retrieval.py](backend/retrieval.py): section-aware chunking, BM25 + TF-IDF vector search (+ optional API embeddings), Reciprocal Rank Fusion, second-stage re-ranking |
| Agents | [backend/agents.py](backend/agents.py): Query Processing, Planner (sub-query decomposition), Retrieval and Validation agents orchestrated by [backend/pipeline.py](backend/pipeline.py) |
| Responsible AI | [backend/pii.py](backend/pii.py) PII detection/masking (Presidio-style recognisers, Luhn-checked cards), [backend/safety.py](backend/safety.py) prompt-injection and harm screening (+ optional Llama Guard), sentence-level evidence verification (hallucination check), citation audit, confidence score, regenerate / abstain path, audit log |
| User interaction | Chat with citations, confidence and agent trace; monitoring dashboard; human-review queue; feedback; evaluation page |

### Request flow
1. Mask PII, then run the safety guard (blocked requests are logged and routed to review).
2. Query Processing (intent, synonym expansion) → Planner (sub-queries) → Retrieval (hybrid search + re-rank).
3. Abstain early if retrieval relevance is below `MIN_RETRIEVAL_RELEVANCE`.
4. Generate a cited answer with the LLM (or an extractive answer offline).
5. Validation Agent: every answer sentence must be supported by the retrieved evidence (numbers are checked explicitly). On failure it regenerates once with a stricter prompt, then falls back to an extractive answer, then abstains.
6. Confidence = 0.4 × retrieval relevance + 0.4 × faithfulness + 0.2 × citation accuracy. Low-confidence answers are flagged for human review.
7. A masked audit record (latency per stage, tokens, cost, decision) is stored; optional Application Insights event.

### Evaluation (`/evaluation`, `GET /api/eval?n=20`, or `python scripts/run_eval.py`)
Four baselines (standalone LLM, basic RAG, RAG + agents, full system) on a gold set in [data/eval/eval_set.json](data/eval/eval_set.json):
Precision@K, Recall@K, MRR, NDCG@K; RAGAS-style faithfulness, answer relevance, context relevance; citation accuracy; hallucination rate; G-Eval (LLM-as-judge, only when an LLM is configured); latency P50/P95; tokens; cost per query; privacy compliance rate, unsafe-prompt block rate, abstain rate on out-of-scope questions, audit completeness.

## Run locally (no Docker)

Requirements: Node 20+ and Python 3.9+.

```powershell
npm install
copy .env.example .env.local     # optional: add a free LLM key such as GEMINI_API_KEY or GROQ_API_KEY
npm run dev                      # Next.js on :3000 and the Python API on :8000 (proxied via /api)
```

Without any key the app still works end to end in offline mode. Run the evaluation from the CLI with `py scripts/run_eval.py` (Windows) or `python3 scripts/run_eval.py`.

Optional: `py scripts/build_embeddings.py` (needs a provider with an embeddings API, e.g. Gemini) writes `data/embeddings.json`; set `EMBEDDINGS_ENABLED=true` to add dense embeddings as a third retrieval signal.

## Deploy the Azure resources (Bicep)

Prerequisites: Azure CLI with Bicep (`az bicep install`) and an Azure subscription.

```powershell
az login
az group create -n rg-agent-assist -l centralindia
az deployment group create -g rg-agent-assist -f infra/main.bicep -p infra/main.bicepparam `
  -p adminObjectId=$(az ad signed-in-user show --query id -o tsv)
```

Add `-p deployOpenAI=true` to also create an Azure OpenAI account with `gpt-4.1-mini` (chat) and `text-embedding-3-small` (embeddings) deployments (billed per token; requires Azure OpenAI access on your subscription). Leave it off to stay on a free-tier provider.

What gets created: a Storage account (tables `audit`, `feedback`, `review` and a private `knowledge-base` container), Key Vault (RBAC) holding `AZURE-STORAGE-CONNECTION-STRING`, `APPLICATIONINSIGHTS-CONNECTION-STRING` and optionally `AZURE-OPENAI-API-KEY`, a Log Analytics workspace (daily cap 1 GB) and workspace-based Application Insights. Storage, Key Vault and the free allowances on Log Analytics cost only cents a month for a POC.

Copy the secrets into Vercel (Vercel cannot use Azure managed identity):

```powershell
az keyvault secret show --vault-name <keyVaultName> --name AZURE-STORAGE-CONNECTION-STRING --query value -o tsv
```

## Deploy to Vercel

1. Push this folder to a Git repository and import it in Vercel (framework preset: Next.js, no build overrides). `api/*.py` are detected as Python serverless functions and `vercel.json` bundles `backend/` and `data/` with them.
2. Add environment variables (see [.env.example](.env.example)): an LLM key, `AZURE_STORAGE_CONNECTION_STRING`, `APPLICATIONINSIGHTS_CONNECTION_STRING` and **`ADMIN_TOKEN`** (protects monitoring, review and evaluation; enter it in the page header).
3. Deploy. Or from the CLI: `npx vercel --prod`.

Without `AZURE_STORAGE_CONNECTION_STRING` the audit log lives in `/tmp` on the function instance and is lost on cold start; configure it for a durable log. 

## Manage the knowledge base (upload, convert, reindex)

Open **Knowledge** in the app (admin token required; on Vercel the app refuses admin routes until `ADMIN_TOKEN` is set).

- **Upload** PDF, Word (`.docx`), Excel (`.xlsx`), CSV, TXT or Markdown files (up to 4.4 MB each, a Vercel request limit). Conversion to Markdown happens inside the Python API ([backend/convert.py](backend/convert.py)): Word headings, lists and tables, Excel sheets (each row becomes a `Header: value` line, dates are decoded), and PDF headings are detected heuristically, with page numbers in the section titles. Legacy `.doc` / `.xls` and scanned (image-only) PDFs are rejected with a clear message.
- **Storage**: the original file goes to `original/<id>/`, the converted Markdown to `md/<id>.md` and the chunk embeddings to `emb/<id>.json` in the `knowledge-base` blob container created by the Bicep. Without `AZURE_STORAGE_CONNECTION_STRING` a local folder is used (not durable on Vercel).
- **Reindex without redeploy**: uploads, edits and deletes rebuild the index of the instance that handled them immediately. Every other instance re-checks the container listing at most every `KNOWLEDGE_REFRESH_SECONDS` (default 20) and rebuilds when something changed.
- **Review and edit**: the page shows the converted Markdown and lets you correct it (`## Heading` sections become chunks), re-embedding on save. Uploading a file with the same title replaces that document; an uploaded document with the same id as a bundled one overrides it.
- Uploads are scanned for personal-data patterns and warn you; embeddings need `EMBEDDINGS_ENABLED=true` and an embeddings deployment, otherwise keyword + TF-IDF retrieval is used.

API: `GET /api/docs`, `GET /api/docs?id=`, `POST /api/docs?action=upload&filename=&title=&category=` (raw file body), `action=update|delete|reindex` (JSON body).

## Limits of this POC (deliberate trade-offs)

- **Uploads**: 4.4 MB per file (Vercel's 4.5 MB request cap); no OCR; legacy `.doc` / `.xls` are not converted; PDF structure detection is heuristic, so check the converted Markdown for complex layouts.
- **PII**: pattern recognisers (email, phone, card, Aadhaar, PAN, SSN, IBAN, IP, API keys), not a full Presidio/spaCy NER stack, which would exceed Vercel's function size limit. Person names are not detected.
- **"Dense" retrieval** is TF-IDF over words, bigrams and character n-grams unless embeddings are enabled; BM25 + vectors are fused with RRF and re-ranked.
- **Hallucination check** is lexical evidence support, not an NLI model. G-Eval uses the same LLM as judge.
- **Rate limiting** is per function instance (best effort) to protect free-tier quotas.
- The Azure Table Storage client (SharedKeyLite signing, stdlib) and the Application Insights call were written against the REST docs but have not been exercised against a live account in this environment; validate after provisioning.
- Vercel function limits apply (60 s `maxDuration`); with a live LLM keep the evaluation run to a few questions.
# PESCapstone
