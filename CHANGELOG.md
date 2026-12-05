# Changelog

## 2026-12-05

### P3 dogfooding and launch assets

- Added local, privacy-preserving funnel analytics: `career_copilot/analytics.py`, SQLite `funnel_events`, `GET /analytics/funnel`; only event name/session id are stored, never search text or resume content.
- Added a developer dogfooding run (`docs/p3-dogfooding.md`): zero-key demo, search → generate → PDF download → applied → funnel all recorded.
- Added a launch blog draft (`docs/blog/grounded-resume.md`), a 3-minute demo script (`docs/video-script.md`) and measured resume bullets (`docs/resume-bullets.md`).
- Funnel events are now recorded only after successful business stages, not on HTTP 200 alone; failed `/search` no longer inflates conversion. Full suite is now 289 passed; ruff clean.
- Limits: no real users or interviews yet; public deployment still requires Render/HF credentials.

### P2 retrieval and evaluation

- Added `career_copilot/embeddings.py` (offline hash baseline + optional OpenAI-compatible embedder) and `career_copilot/vector_store.py` (in-memory/JSON vector store).
- Extended `rank_project_profiles` with optional embedding scoring; production default remains BM25 + exact skill overlap because the hash baseline did not improve Recall@5.
- Added 50 synthetic role-family retrieval cases (`eval/retrieval_cases.jsonl`) and `eval/run_retrieval_eval.py` with Recall@5/MRR/nDCG@5 and `--compare` ablation.
- Added 50 synthetic evidence cases (`eval/hallucination_cases.jsonl`) and `eval/run_hallucination_eval.py`.
- Added `eval/llm_judge.py` (4-dimension rubric + Spearman) and `eval/run_judge.py`; 30 synthetic calibration rows are explicitly marked `synthetic`.
- Added nightly workflow for offline eval, retrieval ablation and evidence regression.
- Full suite is now 286 passed; ruff clean. Limits: synthetic rather than human-labeled; hash embeddings underperform; LLM judge has no human calibration yet.

### P1 agent capability and observability

- Added `career_copilot/tools.py`: 5 LangChain tools — `search_jobs`, `fetch_jd`, `retrieve_projects`, `audit_resume`, `generate_resume`.
- Added `career_copilot/structured.py`: Pydantic JD/match schemas, `with_structured_output` and one retry on validation failure; `parse_jd` falls back to the existing JSON/rules path.
- Added conditional graph node `check_fit` with a `blocked` terminal branch, plus optional `checkpointer` / `interrupt_before` support for pause/resume before generation.
- Added `career_copilot/observability.py`: SQLite `trace_runs` / `trace_spans`, success rate, p50/p95, token/cost aggregation, and `GET /metrics`.
- Added `POST /resume/stream` (SSE start/done/error).
- Added `docs/agent.md`; full suite is now 274 passed, ruff clean.
- Limits: SSE is not token-level; checkpointing is in-memory unless a saver is supplied; pipeline-level fit gate is opt-in.

### P0 public readiness

- Added `DEMO_MODE=1`: zero-key, fully fictional demo data (`career_copilot/demo_data.py`) that runs search → prepare → generate → PDF download without any LLM or search provider.
- `/health` now reports `demo_mode`; `/run` and `/search` accept an empty profile only in demo mode.
- Added MIT `LICENSE`, GitHub Actions CI for Python 3.11/3.12 (ruff + pytest), `render.yaml`, and deployment steps for Render / Hugging Face Spaces.
- Rewrote README for a public audience: first-screen demo, honest metrics table, architecture, API, security boundaries and known limitations.
- Added `docs/assets/` screenshots + animated demo, `docs/evaluation.md`, and anonymized real-JD/live benchmark reports under `docs/`.
- Full suite is now 259 passed; ruff clean.

### Fit gate / evidence / productionization

- Added `career_copilot/fit_gate.py`: per-job fit verdict and a generation gate. Low match/coverage jobs are marked 「不建议投」 and refused unless the user explicitly forces generation.
- Added `career_copilot/evidence.py`: claim-level evidence ledger against the user's profile/project material; flags unsupported numbers and overclaiming phrases, shown as 「待核对」 in the quality panel.
- Added `career_copilot/live_benchmark.py` and `eval/run_live_benchmark.py` to summarize real-model outputs; documented the 18-job benchmark and its limits.
- Added manual JD import: `career_copilot/jd_import.py`, `imported_jds` SQLite table, `/jd/import`, `/jd/imported`, `DELETE /jd/imported/{id}`.
- Added optional `APP_API_TOKEN` write-API guard, `Dockerfile`, `.dockerignore` and `docs/deployment.md`.
- Test suite is now 258 passed; ruff clean.

### Real-resume style calibration

- Added `career_copilot/resume_style.py` and wired a 0–100 writing-style score into the quality report.
- Added `eval/style_cases.jsonl` (2 compact cases) and style checks for skill walls, overclaiming, long bullets and weak verbs.
- Calibrated six writing rules from 12 anonymized resume samples; raw screenshots/OCR stay local under `.tmp/` and are not committed.
- Updated `rules.md`, `RESUME_PROMPT` and the Web quality panel; full suite is 239 passed.

### Evaluation / retrieval

- Added an offline golden-case evaluation harness in `eval/`: pass rate, quality score, JD keyword coverage, metric count, bullet budget and project recall@3/MRR.
- Added 4 synthetic cases covering backend, Agent, frontend and data-analysis roles; baseline 4/4 pass, recall@3 100%, MRR 0.875.
- Upgraded project retrieval from BM25-only to a hybrid of normalized BM25 (0.65) and exact JD-skill overlap (0.35), with an offline regression test.
- Added `tests/test_evaluation.py`; full suite is 239 passed.

## 2026-12-04

### Search recall

- Added synonym query expansion for AI/backend/frontend/data/product/design/test/SRE roles.
- Added configurable `SEARCH_QUERY_VARIANTS` (default 4) query groups.
- Added shortfall warning when requested results are not returned by the upstream search provider.
- Added clickable BOSS/智联/牛客/实习僧/猎聘/前程无忧/拉勾 site-search fallback links in the result page.
- Kept `job_pk`/discussion/company links from being presented as job-detail links.

### Candidate materials / context

- Added DOCX template filling via `docxtpl`: templates containing `{{ name }}` / `{% for e in experience %}` placeholders preserve their original design.
- Added RapidOCR fallback for image templates and image examples.
- Added jieba + BM25 project retrieval: long project lists are ranked against the JD before entering the prompt.
- Raised project source sampling: 40 files, 3000 chars/file, 20 code points.
- Raised resume context budgets: profile 20000 chars, projects 12000 chars, extra notes 6000 chars.
- Added a generated-resume quality audit: JD skill coverage, quantified outcomes, vague verbs, duplicate items, structure and one-page density.

### Resume style

- Added 8 role style profiles with body size, leading, section style, logo/color rules.
- Added per-brand palette derivation: light tag background, border and separator colors from the Logo primary color.
- Added full-width company title band for technical profiles; no small floating tag.
- Fixed PDF pagination failure caused by nested title tables.

### Privacy / repository

- `.env` and secret files are ignored; only `.env.example` is committed.
- Added a local test-data reset control and `?reset=1` URL.
- Anonymized public test fixtures.
- Rewrote Git author email history to a GitHub noreply address.
