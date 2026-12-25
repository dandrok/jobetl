# JobETL

JobETL automates the ingestion, filtering, and scoring of software engineering job postings against candidate profile briefs.

The pipeline discovers listings from supported job boards, extracts full offer descriptions (using Jina Reader with an automated Cheerio HTML-to-text fallback), scores each role using DeepSeek Flash (`deepseek-flash`), and stores deduplicated results in PostgreSQL via **Drizzle ORM**. Alerts are dispatched through Resend as a unified digest with real-time scraper health telemetry, with optional bi-directional synchronization to Notion.

## The Idea In 30 Seconds

- Select job boards and query filters.
- Define one or more profile match briefs (`cv.md`, `cv-ai.md`, ...).
- Execute the pipeline across all enabled profiles or target a specific lane with `--profile`.
- Review candidates exceeding the matching threshold in the terminal, via email digests, or through the web dashboard.

## Stack

- **Runtime:** Node.js + TypeScript
- **Job Sources:** `justjoin.it`, `nofluffjobs`, `bulldogjob`, `pracuj.pl`, `thesmartjobs.com`, plus three remote feeds — `weworkremotely.com` (RSS), `remoteok.com` (JSON), `himalayas.app` (JSON, cursor-paginated)
- **Full-Offer Extraction:** Jina Reader API (with automated local Cheerio HTML-to-text fallback)
- **AI Matching:** DeepSeek Flash (`deepseek-flash`, served by V4.1 Flash) via the Vercel AI SDK (`generateText` + `Output.object`)
- **Storage:** Containerized PostgreSQL managed with **Drizzle ORM**
- **Dashboard:** Svelte 5 + Vite (behind an authenticated Node.js API with Argon2 verification)
- **Alerts:** Resend Email API (consolidated multi-profile digests + scraper health telemetry)
- **Automation:** GitHub Actions (CI only) + host-level cron (scrape, backup)

---

## Architecture & Data Flow

The pipeline uses a decoupled, four-tier architecture designed for speed, resilience, and minimal operating costs:

### 1. Discovery & Validation (Cheerio + Zod)

- **Cheerio** downloads and parses HTML search result pages rapidly without the memory overhead of headless browsers.
- **Zod** acts as a structural firewall (`JobListingSchema`). Job boards frequently alter DOM selectors; any missing field (title, company, URL) is trapped immediately and logged to the Telemetry monitor rather than propagating corrupted records into storage.

### 2. Deep Extraction (Jina Reader & Cheerio Fallback)

- **Jina Reader API** (`https://r.jina.ai/`) acts as the primary extractor, resolving target pages, stripping navbars, modals, and tracking scripts, and returning clean Markdown.
- **Cheerio Fallback:** If Jina Reader is rate-limited (HTTP 429), out of credits (HTTP 402), or unreachable, the pipeline automatically fetches raw HTML directly and strips markup locally. This ensures continuous, zero-cost operational resilience.

### 3. Intelligence & Scoring (DeepSeek Flash)

- **DeepSeek Flash (`deepseek-flash`)** evaluates extracted markdown descriptions against profile CV briefs (`cv.md`, `cv-ai.md`, ...).
- DeepSeek provides high reasoning accuracy at minimal token cost, allowing high-throughput candidate evaluation without excessive API overhead.

### 4. Storage & State Management (PostgreSQL + Drizzle ORM)

- **PostgreSQL** runs in a Docker container with persistent named volumes to maintain data across container lifecycles. Deduplication is handled at the application and schema layer by checking job URLs and source IDs against existing records, preventing duplicate processing across subsequent runs.
- **Drizzle ORM** enforces compile-time TypeScript schema safety across queries and migrations, significantly reducing SQL type mismatches and syntax errors.

---

## Pipeline Flow

```mermaid
flowchart TD
    subgraph Discovery [1. Discovery Layer]
        A[Job Boards] -->|Cheerio HTML Fetch| B[Source Adapters]
        B -->|Extract DOM Nodes| C{Zod Schema Validation}
        C -->|Valid| D[(PostgreSQL via Drizzle)]
        C -->|Invalid| E[Telemetry Monitor]
    end

    subgraph Extraction [2. Extraction Layer]
        D -->|Fetch Pending Offers| F{Jina Reader API?}
        F -->|Success| G[Markdown Description]
        F -->|Failure / Rate Limit| H[Direct HTML Fetch]
        H -->|Cheerio Parser| G
    end

    subgraph Intelligence [3. Evaluation Layer]
        G --> DS[DeepSeek Flash]
        DS -->|Evaluate against CV Brief| I{Score >= Threshold?}
        I -->|Yes| J[Status: 'matched']
        I -->|No| K[Status: 'rejected']
        J -->|Persist Decision| D
        K -->|Persist Decision| D
    end

    subgraph Presentation [4. Presentation & Alert Layer]
        D -->|Bi-directional Sync| L[(Notion Database)]
        D -->|Local API Queries| M[Vite/Svelte Dashboard]
        CLI[Pipeline Runner] -->|Consolidated Digest & Health Telemetry| R[Resend Email API]
        R -->|HTML Newsletter| Inbox((Your Inbox))
    end
```

---

## API Keys & Environment Variables

Required for core pipeline execution:

- `DEEPSEEK_API_KEY`: Authentication key for DeepSeek Flash matching.
- `DATABASE_URL`: PostgreSQL connection string (must use loopback in local dev).

Optional:

- `JINA_API_KEY`: Bearer token for Jina Reader. If omitted or exhausted, the pipeline falls back to Jina's keyless tier and then to the local Cheerio extractor.
- `RESEND_API_KEY`, `SENDER_EMAIL`, `RECIPIENT_EMAIL`: When configured, dispatches a consolidated HTML digest across all enabled profiles. Features daily heartbeat delivery (even on 0 matches) with an embedded Scraper Health Monitor widget.
- `NOTION_TOKEN`, `NOTION_DATABASE_ID`: Required only if using Notion bi-directional synchronization.
- `LANGFUSE_TRACING`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`: Optional
  Langfuse tracing for scoring calls. Nothing is traced unless `LANGFUSE_TRACING=true` and both
  keys are present.

---

### LLM tracing (optional)

`src/core/tracing.ts` starts an OpenTelemetry tracer provider with Langfuse's span processor and
registers the AI SDK 7 integration (`registerTelemetry` + `LangfuseVercelAiSdkIntegration`) once
per CLI invocation, so every `generateText` scoring call lands in Langfuse as a trace — prompt,
output, tokens and latency — without the matcher importing anything tracing-aware.

Traces go to a **local** Langfuse stack, not Langfuse Cloud. Start it once (six containers:
web, worker, Postgres, ClickHouse, Redis, MinIO) and wait for the UI before scraping — events
sent before ingestion is ready are dropped:

```bash
npm run langfuse:start   # docker compose -f docker-compose.langfuse.yml up -d
open http://localhost:3100   # admin@jobetl.local / jobetl-langfuse
```

The stack provisions the project and its API keys on first boot, matching `.env.example`:

```env
LANGFUSE_TRACING=true
LANGFUSE_PUBLIC_KEY=pk-lf-jobetl-local
LANGFUSE_SECRET_KEY=sk-lf-jobetl-local
LANGFUSE_BASE_URL=http://localhost:3100
```

Then `npm run dev -- --profile ai` and watch the traces appear in the UI. To point at Langfuse
Cloud instead, set `LANGFUSE_BASE_URL=https://cloud.langfuse.com` and use that project's keys.

Two things to keep in mind:

- **Runtime:** the Langfuse SDK needs Node.js 22+, which is what `package.json` now declares
  (`engines`). The older trace-free path still runs anywhere the rest of the pipeline runs.
- **Volume:** one trace per scored offer, all local, so there is no free-tier budget to watch.
  Leave `LANGFUSE_TRACING` off in `.github/workflows` anyway — spans only help while debugging
  matching, and the CI runner has no collector to talk to.
- **Flush:** spans ship in batches. `cli.ts` awaits `flushTraces()` in a `finally`, because a CLI
  that exits right after its last score drops the pending batch. `npm run langfuse:stop` keeps
  the volumes, `docker compose -f docker-compose.langfuse.yml down -v` wipes them.

A misconfigured setup fails soft: `LANGFUSE_TRACING=true` without both keys logs a warning and
runs untraced rather than failing a run that already paid for Jina fetches and DeepSeek scores.
The same holds when the exporter itself refuses to start.

`@opentelemetry/api` is pinned to exactly `1.9.0`: Langfuse's OTLP exporter peer range stops below
that, and `@opentelemetry/sdk-node` is held on the `0.223.x` line so the bundled OTLP exporter
stays inside the same range. Bump them together, not one at a time.

## Python Job Agent (v1 + tailored CV tool)

`agent/` is a Python 3.15 LangGraph assistant for chatting with the stored jobs. It answers
read-only questions over `public.jobs` (search/filter, exact counts, fetch full listing),
explains fit pros/cons against `cv.md` / `cv-ai.md`, and generates a verified one-page tailored
CV for one offer on demand (`create_tailored_cv`).

Preferred interface — Textual TUI with rendered Markdown answers:

```bash
cd agent
uv sync
uv run python -m jobetl_agent.tui --thread cli
# fresh conversation:
uv run python -m jobetl_agent.tui --new-thread
```

The TUI streams DeepSeek tokens into a live Markdown widget while showing an animated spinner
and tool-progress status (`calling search_jobs…`). Keys: `/new` (or `Ctrl+N`) starts a new
thread, `Ctrl+Q` quits, `/quit`/`exit` also exit. A plain line-based CLI remains available:
`uv run python -m jobetl_agent.cli chat --new-thread`.

- **Tools (read-only jobs):** `search_jobs` (slim rows, never `offer_markdown`), `count_jobs`
  (exact totals with the same filters), `get_job` (full markdown), `get_profile_brief`
  (allowlisted `cv.md` / `cv-ai.md`), plus `create_tailored_cv(external_id)` which drafts a
  tailored one-page CV from the Hermes bullet bank + master CV, renders PDF/DOCX via the
  Hermes `cv_md2pdf.py` script, verifies one-page fit + claim/layout checks (max 2 attempts),
  and writes `cv.md`, `cv.pdf`, `cv.docx`, upload-named copies, `render-check.txt`,
  `preview-p1.png`, `metadata.json` under `CV_OUTPUT_DIR`.
- **CV assets / output:** copy the Hermes `cv-base` files (`bullet-bank.md`, `master-cv.md`,
  `cv_md2pdf.py`) into gitignored `data/cv-base/` (or set `CV_ASSETS_DIR`, including an
  absolute vault `_base` path so Hermes updates are picked up live). Output defaults to
  gitignored `data/cv-offers/<YYYY-MM-DD>-<company>/` with `cv.md`, `cv.pdf`, `cv.docx`,
  `Patryk_Stusik_CV_<Company>_<Tech>.pdf/.docx`, `render-check.txt`, `preview-p1.png`,
  `metadata.json` (plus `failed/` when retries are exhausted); set `CV_OUTPUT_DIR` to write
  into the vault image layout instead. Re-running the same `external_id` reuses its folder.
  Relative `CV_ASSETS_DIR`/`CV_OUTPUT_DIR` values resolve against the repo root.
- **CV requirements / privacy:** `create_tailored_cv` needs `offer_markdown` on the job row and
  refuses to invent a CV when it is missing. The pipeline has stored markdown for newly
  matched jobs since **2026-07-13**; ~354 older matched rows (June–July 2026) predate that and
  are not CV-ready. The inner CV draft LLM call deliberately does not inherit Langfuse
  callbacks so full CV text is not exported; the outer tool call only records verdict/paths.
  Sensitive CV asset text is masked in other traces alongside the profile briefs. Requires
  `soffice`/LibreOffice on PATH, plus `python-docx` and `pymupdf` (installed by `uv sync`).
- **Memory:** conversation threads are persisted in Postgres in the `langgraph` schema
  (`LANGGRAPH_SCHEMA` override allowed).
- **Env:** uses `DATABASE_URL`, `DEEPSEEK_API_KEY`, optional `AGENT_MODEL`
  (default `deepseek-flash`), plus the same `LANGFUSE_*` variables as the scoring pipeline.
  For the GCP VM set `LANGFUSE_BASE_URL=https://cloud.langfuse.com` explicitly — the
  agent config defaults to the local stack URL.
- **Secret safety:** settings render secrets masked; errors/logs scrub collected secrets
  (including DB passwords in URL query parameters); config fails soft when Langfuse is off or
  misconfigured. The Langfuse client masks secret values and replaces `cv.md` / `cv-ai.md`
  content with `[REDACTED_PROFILE_BRIEF]` before export (raw and JSON-escaped forms are
  scrubbed regardless of whether the collector is local or Cloud).
- **Tests:** `cd agent && uv run pytest -q && uv run ruff check src tests` (includes headless
  Textual `Pilot` tests for the TUI).
- **Local vs GCP:** the laptop has IPv4 so Langfuse Cloud export works locally. An IPv6-only GCP
  VM cannot reach `cloud.langfuse.com` (no AAAA record) — keep `LANGFUSE_TRACING=false` there,
  or run the agent locally against a synced copy of `public.jobs`.

## Quick Setup

1. Install dependencies:

   ```bash
   npm install
   ```

2. Provision environment configuration and CV briefs:

   ```bash
   cp .env.example .env
   cp cv.example.md cv.md
   cp cv-ai.example.md cv-ai.md
   ```

   > [!IMPORTANT]
   > Candidate brief files (`cv.md`, `cv-ai.md`) contain personal PII and are strictly excluded via `.gitignore`. When deploying to production servers, manually provision these files via secure transport (`scp`), or ensure unprovisioned profiles have `enabled: false` in [`src/core/config.ts`](src/core/config.ts) to prevent `ENOENT` pipeline halts.

3. Configure `.env` with strong credentials. Never reuse default passwords:

   ```env
   # Bind strictly to 127.0.0.1 to avoid exposing the database across external interfaces
   DATABASE_URL=postgres://jobetl_user:<your_strong_password>@127.0.0.1:5432/jobetl
   ```

4. Configure profiles in [`src/core/config.ts`](src/core/config.ts): configure `enabled`, `resumeMarkdownPath`, `matchThreshold`, `emailSubjectPrefix`, and source query parameters. Source filters accept `keywords` (an array, preferred) or `keyword` (legacy single term). `maxListings` is the total budget per source and is split evenly across the configured terms, so adding terms broadens coverage without multiplying the scoring volume.

5. Start the local database container and apply Drizzle migrations:
   ```bash
   npm run db:start
   npm run db:migrate
   ```

---

## Execution Commands

### Scraper Health Smoke Testing

Execute non-destructive HTTP and DOM parsing validation across all configured job boards without LLM scoring or database mutations:

```bash
npm run check:sources
```

### Full Ingestion Pipeline

Run all enabled profiles sequentially (`software` is enabled by default; `ai` executes only when `ai.enabled` is toggled to `true` in configuration):

```bash
npm run dev
```

**Freshness window and cross-board dedupe.** Each source config takes `maxAgeDays`
(default **14**): a listing whose board publishes a date is dropped when it is older
than the window, which is what stops a newly enabled board from backfilling its whole
archive into one run (and one email). Listings with no published date are kept.
After discovery the pipeline also collapses the same vacancy found on several boards
(`src/scrapers/fingerprint.ts`, company + normalised title), so a role advertised on
four boards costs one Jina fetch and one DeepSeek score, not four. The remote feeds
additionally filter on Europe eligibility (`src/scrapers/location.ts`); set
`polandOnly: false` in a source's filters to switch that gate off.

Target a specific profile and/or source adapter:

```bash
npm run dev -- --profile software
npm run dev -- --profile software --source justjoinit
npm run dev -- --source nofluffjobs
```

Review top matches directly in the terminal:

```bash
npm run report
```

### Web Dashboard

The dashboard provides interactive metrics (_Total Evaluated_, _Matched_, _Applied_, _Not Interested_, _Average Score_), status segment filtering, and a drawer view for offer inspection.

1. Generate the Argon2 password hash:

   ```bash
   npm run hash:password
   ```

   Save the resulting string into `DASHBOARD_PASSWORD_HASH` in `.env`. The API server refuses to boot if this hash is missing.

2. Launch API backend and Vite UI concurrently:
   ```bash
   npm run dashboard   # API on :3001 + Vite UI on :3000
   ```

Optional Notion synchronization:

```bash
npm run import:notion
npm run sync:notion
```

---

## Production Deployment & Operational Security

Production runs on a **Google Cloud Always Free `e2-micro`** (IPv6-only, no external IPv4) with **no public web exposure**. The full runbook, including the exact `gcloud` commands and the AWS teardown, is [`deployment.md`](deployment.md).

- **Hosting & Isolation:** Ubuntu Linux, 1 GB RAM + 2 GB swap. Node binds strictly to loopback (`127.0.0.1:3001`) and is supervised by **PM2** (`ecosystem.config.cjs`), running the compiled `dist/cli.js serve` rather than `tsx`.
- **No public listener:** Nginx listens on `127.0.0.1:8080` only and is reached through an SSH tunnel. There is no certificate, no public DNS record and no open 80/443 — SSH encrypts the hop, and the loopback vhost lives in `ops/nginx/jobetl-loopback.conf`.
- **Database Security:** PostgreSQL runs in Docker bound to `127.0.0.1:5432`. It is never exposed; inspect it with `ssh -N -L 5433:127.0.0.1:5432` plus `npm run db:studio`.
- **Scheduling (Cron):** Two entries, both holding the same `flock` so a scrape never overlaps a deploy — see `ops/crontab.example`:
  ```text
  0 11,19 * * *  node dist/cli.js scrape                 # compiled bundle, not tsx/npm run dev
  15 3 * * *     ops/backup-db.sh                        # validated nightly dump
  ```
  Output lands in `logs/crawler.log` and `logs/backup.log`; rotate with `/etc/logrotate.d/jobetl` to prevent disk exhaustion:
  ```text
  /home/ubuntu/jobetl/logs/*.log {
      daily
      rotate 7
      compress
      delaycompress
      missingok
      notifempty
      copytruncate
  }
  ```
- **Deployment:** Pushed from the operator's laptop (`ops/deploy-local.example.sh` → gitignored `scripts/deploy.local.sh`). The VM is IPv6-only, `github.com` has no AAAA record so it cannot fetch its own source, and GitHub-hosted runners have no IPv6 egress so they cannot SSH to it. The script rsyncs the tree, then builds and reloads under the same `flock` the scraper uses, with a readiness check before the revision is recorded. `.github/workflows/deploy.yml` is a `workflow_dispatch` stub that explains this.
- **IPv4-only dependencies:** the host has no IPv4 egress, so `nofluffjobs` is disabled in `src/core/config.ts` — it is the only one of the eight supported sources without an AAAA record. The **four boards enabled by default** (`justjoin.it`, `bulldogjob`, `pracuj.pl`, `thesmartjobs`) plus the three optional remote feeds are all dual-stack, as are Jina, DeepSeek, Resend and Notion, and the install path (npm, Docker Hub, Ubuntu archive, NodeSource).

---

## Verification & Code Quality

Before pushing commits, run the repository's mandatory pre-flight check:

```bash
npm run check
```

This single command atomically runs:

- Prettier code style validation (`npm run format:check`)
- ESLint static analysis (`npm run lint`)
- Svelte 5 & UI TypeScript validation (`npm run check:ui`)
- TypeScript production build (`npm run build`)
- Vitest unit & integration test suites (`npm test`)
