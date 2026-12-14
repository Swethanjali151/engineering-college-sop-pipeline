# Engineering College Mental Wellness Crisis Response SOP Pipeline

Complete working end-to-end prototype and operator manual for generating, auditing, repairing, and publishing a legally grounded **Engineering College Mental Wellness Crisis Response SOP** (`EC-MWCR-SOP-2026`).

---

## 1. Architecture Overview

The pipeline separates **deterministic control & statutory locks** from **bounded LLM synthesis** across five specialized agents/stages:

1. **`PlannerAgent` (`src/sop_pipeline/agents/planner.py`)**: Validates the 8-chapter DAG (`config/chapter_plan.json`), loads canonical static rules (`config/static_registry.json`) and institutional profile (`config/campus_profile.json`), and computes SHA-256 input hashes.
2. **`ResearcherAgent` + `HybridRetriever` (`src/sop_pipeline/rag/`)**: Ingests the 4 authoritative corpora (`corpora/`) into SQLite FTS5 with page/section provenance, executes BM25 + TF-IDF cosine hybrid search with Reciprocal Rank Fusion (RRF), filters out superseded or out-of-jurisdiction sources, quarantines prompt-injection payloads, and enforces an **Abstention Gate** if evidence is insufficient.
3. **`GeneratorAgent` (`src/sop_pipeline/agents/generator.py`)**: Computes token budgets with a 15% context cushion (`src/sop_pipeline/context_budget.py`), synthesizes schema-validated JSON chapters, detects output truncation and unresolved placeholders, and performs bounded retries.
4. **`AuditorAgent` (`src/sop_pipeline/agents/auditor.py`)**: Evaluates each chapter against a **100-point parameter rubric** and **7 hard-fail gates** (malformed output, unresolved placeholders, unsupported/fabricated citations, static registry conflicts, RAG abstention, injection contamination, and cross-chapter contradictions).
5. **`PublisherAgent` (`src/sop_pipeline/agents/publisher.py`)**: Blocks publication (`publication_report.json`) unless every chapter reaches `AUDITED_PASS` with score >= `75.0` and zero hard-fail gates; otherwise compiles `SOP_COMPLETE.md` and `SOP_COMPLETE.json`.

For the full design specification and Architecture Decision Records, see [`DESIGN.md`](DESIGN.md).

---

## 2. Repository Layout

```text
├── config/
│   ├── static_registry.json      # Canonical helplines (112, 14416, 1800-599-0019), MHA 2017 / DPDP rules, SLA ceilings
│   ├── chapter_plan.json         # 8-chapter DAG (CH01..CH08)
│   └── campus_profile.json       # Dynamic institutional bindings
├── corpora/
│   ├── legal_regulatory/         # MHA 2017, UGC 2023, DPDP 2023 (+ superseded MHA 1987 trap doc)
│   ├── public_health/            # WHO LIVE LIFE, NIMHANS Gatekeeper/Tele-MANAS, CDC Postvention
│   ├── institutional_ops/        # Campus Security, Hostel Warden, Dean Academic Accommodation
│   └── approved_templates/       # SBAR Handoff, 5-Min Action Card, Parent Call Script, 24h Incident Log
├── src/sop_pipeline/
│   ├── cli.py                    # CLI entry point (generate, audit, both)
│   ├── config.py                 # Precedence: CLI > OS env > .env > defaults
│   ├── checkpoint.py             # Atomic state machine & stale checkpoint detection
│   ├── context_budget.py         # Token budgeting, cushion, dynamic output cap, truncation detection
│   ├── providers.py              # MockLLMProvider (with fault hooks) + OpenAI / Gemini HTTP adapters
│   ├── static_registry.py        # Static conflict & version checks
│   ├── pipeline.py               # Orchestrator with chapter/SOP continuation & targeted repair
│   ├── rag/                      # ingestion.py, retriever.py, security.py
│   └── agents/                   # planner.py, researcher.py, generator.py, auditor.py, publisher.py
├── tests/                        # Unit, CLI, RAG security, and all 13 fault-injection tests
├── scripts/build_release_zip.py  # Builds clean source ZIP from git HEAD
├── .env.example
├── pyproject.toml
└── requirements.txt
```

---

## 3. Clean-Environment Setup

### Prerequisites
- Python **3.11+** (verified on Python **3.12.10** with SQLite FTS5)
- Git (optional, for release packaging)

### Step-by-Step Installation (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install --no-build-isolation --no-deps -e .
Copy-Item .env.example .env
```

*(Note: Core runtime and hybrid RAG require zero external PyPI packages—everything runs on Python 3.11+ stdlib + SQLite FTS5. Optional live LLM calls only require setting `SOP_LLM_PROVIDER=openai|gemini` and the corresponding API key in `.env`.)*

### Step-by-Step Installation (Linux / macOS)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install --no-build-isolation --no-deps -e .
cp .env.example .env
```

---

## 4. Running Tests (Including All 13 Fault-Injection Scenarios)

```powershell
python -m unittest discover -s tests -v
```

---

## 5. CLI Usage & Command Examples

### Precedence Order
1. **CLI flags** (highest)
2. **OS environment variables**
3. **`.env` file**
4. **Built-in defaults** (lowest)

### Exit Codes
| Code | Meaning |
|---:|---|
| `0` | Success (all requested operations succeeded; SOP published in `both`/`audit`) |
| `1` | General runtime or configuration error |
| `2` | Audit or publication quality gate failed (`PARTIAL_BLOCKED` / `PUBLICATION_BLOCKED`) |
| `3` | RAG abstention / insufficient evidence failure |
| `4` | LLM provider timeout or retry exhaustion |
| `5` | Stale checkpoint or static-registry version integrity failure |

### Standard Workflows

```powershell
# 1. Full end-to-end mock pipeline (research -> generate -> audit -> publish)
sop-pipeline --mode both --run-id demo-full

# 2. Generation-only mode (produces chapters without auditing or publishing)
sop-pipeline --mode generate --run-id demo-split

# 3. Audit-only mode on existing generated chapters (audits & publishes if passing)
sop-pipeline --mode audit --run-id demo-split

# 4. Simulate interrupted run (only CH01..CH03), then resume remaining CH04..CH08
sop-pipeline --mode both --run-id demo-resume --chapters CH01,CH02,CH03
sop-pipeline --mode both --run-id demo-resume --resume

# 5. Fault injection + targeted repair of failed chapter
sop-pipeline --mode both --run-id demo-repair --fault-profile unresolved_placeholder
sop-pipeline --mode both --run-id demo-repair --resume --repair CH03 --fault-profile unresolved_placeholder
```

*(If running without `pip install -e .`, invoke `PYTHONPATH=src python -m sop_pipeline.cli ...`.)*

---

## 6. Local Web Dashboard & GitHub Pages Live Deployment

### Run Local Web Dashboard + Live Python API (`http://127.0.0.1:8000`)
```powershell
$env:PYTHONPATH = "src"
python -m sop_pipeline.web --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000` in your browser to inspect chapters, RAG chunks, 100-point rubric scores, run live pipeline modes, trigger fault profiles, and run targeted chapter repair.

### Publish Live via GitHub Pages (`docs/`)
`docs/` contains a self-contained static build (`index.html`, `styles.css`, `app.js`, and pre-computed `data/sop_showcase.json` regenerated via `python scripts/generate_docs_data.py`).
1. Push the repository to GitHub (`main` branch).
2. Open **Repository -> Settings -> Pages**.
3. Under **Build and deployment**, set **Source** = `Deploy from a branch`, **Branch** = `main`, **Folder** = `/docs`, and click **Save**.
4. Your live site will publish at `https://<your-username>.github.io/<repo-name>/`.

