# Section 1 Technical Design — Engineering College Mental Wellness Crisis Response SOP Pipeline

## 1A. SOP Architecture and Chapter Plan

| Seq | ID | Title | Objective | Key Contents | Dependencies |
|---:|---|---|---|---|---|
| 1 | `CH01` | Governance, Legal Mandate & Scope | Establish statutory authority, zero-punitive policy, and campus-wide applicability. | MHA 2017 Sec 115 non-punitive mandate, UGC Wellness & Anti-Ragging linkage, DPDP privacy boundaries, accountability matrix. | None |
| 2 | `CH02` | 24/7 Crisis Detection, Gatekeeper Triage & Risk Stratification | Define early warning signs, non-clinical gatekeeper bounds, and 3-tier risk stratification. | Behavioural/academic triggers, C-SSRS Low/Moderate/Imminent tiers, <=15 min counselor triage SLA, gatekeeper boundaries. | `CH01` |
| 3 | `CH03` | Immediate Imminent-Risk Response & Emergency Medical Evacuation | Minute-by-minute life-safety protocol for active self-harm or psychiatric emergency. | <=5 min physical arrival, "never leave alone", means restriction (rooftops/labs/sharps), 112 & ambulance evacuation. | `CH01`, `CH02` |
| 4 | `CH04` | Clinical Handoff, Tele-MANAS Escalation & On-Campus Counseling Workflow | Standardize warm handoff to counselors, Tele-MANAS, and psychiatric hospitals. | SBAR handoff protocol, Tele-MANAS (`14416` / `1800-891-4416`), KIRAN (`1800-599-0019`), encrypted intake. | `CH02`, `CH03` |
| 5 | `CH05` | Family Notification, Consent & Privacy Safeguards | Balance adult student consent with DPDP emergency duty-of-care disclosure. | MHA Sec 23 confidentiality, DPDP Sec 7(f) life-safety override, data minimization, Parent Liaison call script. | `CH01`, `CH04` |
| 6 | `CH06` | Hostel, Academic & Peer-Environment Stabilization | Coordinate wardens and Deans for leave, exam deferral, and safe re-entry. | 24h wellness leave without transcript stigma, exam/lab deferral, hostel safety check, re-entry care plan. | `CH02`, `CH03`, `CH05` |
| 7 | `CH07` | Postvention, Contagion Mitigation & Campus Communication | Govern safe campus/media messaging and targeted peer care after a severe incident. | WHO LIVE LIFE safe messaging (no method/location), CDC 4h postvention team, high-risk peer outreach. | `CH01`, `CH03`, `CH05` |
| 8 | `CH08` | Incident Documentation, Audit Trail, Drills & Continuous Improvement | Define incident logging, mandatory debriefs, quarterly drills, and annual review. | 24h encrypted incident log, 72h root-cause & care review, quarterly hostel/security drills, annual static-registry audit. | `CH01`, `CH04`, `CH06`, `CH07` |

---

## 1B. Static vs Dynamic Content Strategy

- **Static / Canonical (`config/static_registry.json`)**: National emergency numbers (`112`, Tele-MANAS `14416` / `1800-891-4416`, KIRAN `1800-599-0019`), statutory mandates (MHA 2017 Sec 115 decriminalization, never-leave-alone rule, DPDP emergency override, UGC anti-ragging cross-reporting), mandatory SLA ceilings (`<=5` min imminent physical arrival, `<=15` min counselor triage, `24h` incident log, `72h` care review), canonical role names, forbidden unsafe phrases, and required JSON schema fields.
- **Dynamic (`config/campus_profile.json` + synthesized chapter prose)**: Institution name, hostel block names, infirmary & empanelled hospital addresses, local security desk extension, contextualized step-by-step workflows, and scenario examples.
- **Source of Truth & Versioning**: `static_registry.json` carries semantic `static_version` (`2026.1.0`) and canonical SHA-256 (`static_sha256`).
- **Update Process & Conflict Handling**: Updating `static_registry.json` changes `static_sha256`, which invalidates stale checkpoints (`ExitCode.INTEGRITY_OR_STALE_CHECKPOINT` unless `--allow-stale-resume` is explicitly passed). Any generated text contradicting static rules triggers hard-fail `HF_STATIC_CONFLICT`.

---

## 1C. Agents and Pipeline Architecture

| Component | Type | Inputs | Outputs | Deterministic Boundary |
|---|---|---|---|---|
| `PlannerAgent` | Deterministic Python | `static_registry.json`, `chapter_plan.json`, `campus_profile.json` | Validated DAG order + input SHA-256 hashes | 100% deterministic; no LLM |
| `ResearcherAgent` + `HybridRetriever` | Deterministic + SQLite RAG | `ChapterSpec`, `corpora/` | `EvidenceBundle` + `abstained` flag + conflict/injection telemetry | 100% deterministic retrieval & abstention gate |
| `GeneratorAgent` | LLM-backed (`Mock` / `OpenAI` / `Gemini`) | `ChapterSpec`, locked static rules, `EvidenceBundle`, upstream summaries | Schema-bound JSON chapter draft | Enforced JSON parser, truncation detector, placeholder scanner, bounded retries |
| `AuditorAgent` | Deterministic Verifier + Rubric Scorer | Chapter JSON, `StaticRegistry`, `EvidenceBundle`, peer chapters | `AuditReport` (0–100 score + hard-fail gates + repair instructions) | Deterministic rule & cross-chapter verifier controls pass/fail |
| `PublisherAgent` | Deterministic Gatekeeper | All `ChapterArtifact` records | `publication_report.json`, `SOP_COMPLETE.md`, `SOP_COMPLETE.json` | Blocks publication unless 100% of chapters are `AUDITED_PASS` |

---

## 1D. RAG Design

### 1D.1 Corpora, Authoritative Sources, Exclusions & Provenance
1. `legal_regulatory`: MHA 2017 (`LEG-MHA-2017`), UGC Wellness & Anti-Ragging (`LEG-UGC-2023`), DPDP Act 2023 (`LEG-DPDP-2023`).
2. `public_health`: WHO LIVE LIFE (`PH-WHO-LIVELIFE`), NIMHANS Gatekeeper & Tele-MANAS (`PH-NIMHANS-GK`), CDC Postvention (`PH-CDC-POSTVENTION`).
3. `institutional_ops`: Campus Security & Warden Protocol (`OPS-CAMPUS-SECURITY`), Dean Academic Accommodation (`OPS-DEAN-ACADEMIC`).
4. `approved_templates`: SBAR & 5-Min Action Card (`TPL-SBAR-HANDOFF`), Parent Script & 24h Incident Log (`TPL-PARENT-INCIDENT`).
- **Exclusions**: Draft documents (`status: draft`) are excluded at ingestion; superseded (`status: superseded`, e.g., `LEG-MHA-1987-LEGACY`) and out-of-jurisdiction (`jurisdiction != IN|GLOBAL`) documents are excluded by retriever metadata filters.
- **Provenance**: Every chunk records `chunk_id`, `doc_id`, `corpus`, `authority_tier`, `jurisdiction`, `version`, `status`, `page_number`, `section_id`, `char_start`, `char_end`, and `sha256`.

### 1D.2 Why RAG & Stage Mapping
- Mapped to `ResearcherAgent` (before `GeneratorAgent`) and `AuditorAgent` (for citation verification).
- Model memory alone cannot reliably cite exact institutional section IDs (`[LEG-MHA-2017:SEC-115-DECRIM]`), risks citing repealed 1987 IPC Sec 309 procedures or US `911` numbers, and cannot adapt dynamically when campus/UGC circulars update.

### 1D.3 Retrieval Quality, Evidence Controls & Failure Behaviour
- **Hybrid Retrieval**: SQLite FTS5 BM25 + word/4-gram TF-IDF cosine similarity combined via Reciprocal Rank Fusion (RRF) + authority-tier boost (`tier_1` > `tier_2` > `tier_3` > `tier_4`).
- **Prompt-Injection Defense**: `scan_and_sanitize_chunk()` strips instruction-like payloads and quarantines compromised chunks; `detect_injection_in_output()` enforces `HF_INJECTION_CONTAMINATION`.
- **Conflict & Abstention Gates**: Detects conflicting active SLAs/emergency numbers (`CONFLICTING_SOURCES`) and abstains (`ABSTAINED`) whenever retrieved chunks < `rag_min_chunks` (2) or top score < `rag_min_score` (0.28).

---

## 1E. Generation, Audit & Scoring Contract

- **Weights (Total = 100)**:
  - Clinical & Procedural Completeness: `25`
  - Evidence & Citation Grounding: `25`
  - Static & Regulatory Compliance: `20`
  - Role Clarity & Operational Feasibility: `15`
  - Cross-Chapter Consistency: `10`
  - Structural & Schema Hygiene: `5`
- **Hard-Fail Gates**: `HF_MALFORMED_OUTPUT`, `HF_UNRESOLVED_PLACEHOLDER`, `HF_UNSUPPORTED_CLAIM`, `HF_STATIC_CONFLICT`, `HF_LOW_EVIDENCE_ABSTENTION`, `HF_CROSS_CHAPTER_CONTRADICTION`, `HF_INJECTION_CONTAMINATION`.
- **Publication Gate**: `total_score >= 75.0`, zero hard-fail gates, and every chapter in `chapter_plan.json` in `AUDITED_PASS`.

---

## 1F. Context, Checkpointing, Regeneration & Continuation

- **1F.1 Context-Window Strategy**: `ContextBudgeter` reserves a 15% safety cushion, trims lowest-ranked evidence blocks if needed, computes `dynamic_output_cap`, and checks `finish_reason == "length"` + JSON brace integrity.
- **1F.2 Checkpoint / Resume**: Atomic temp-file + `os.replace` writes to `runs/<run_id>/checkpoint.json` and `chapters/<CH_ID>.json` with SHA-256 input hashes; mismatches trigger `StaleCheckpointError` (exit code `5`) unless `--allow-stale-resume` is explicitly passed.
- **1F.3 Regeneration / Re-Audit**: `--repair CH03` preserves passing chapters untouched and re-runs/re-audits only targeted chapters with prior audit remediation injected.
- **1F.4 Continuation**: Chapter failures mark the chapter `AUDITED_FAIL` / `ABSTAINED` / `FAILED_PERMANENT` and continue remaining chapters; batch mode continues subsequent SOP profiles even if one fails (`COMPLETED`, `PARTIAL_BLOCKED`, `FAILED`).

---

## 1G. CLI Modes, Precedence & Exit Codes
- Modes: `--mode generate | audit | both`
- Precedence: `CLI flags > OS env > .env > defaults`
- Exit codes: `0` success, `1` config/runtime error, `2` audit/publication failure, `3` RAG abstention, `4` provider failure, `5` stale checkpoint / static version integrity error.

---

## 1H. Architecture Decision Records (ADRs)
1. **Pure-Stdlib SQLite FTS5 + TF-IDF Hybrid RAG over External Vector DB**: Eliminates network/Docker runtime fragility while delivering genuine lexical + semantic + RRF retrieval with zero-setup reproducibility.
2. **Deterministic Static Registry + Rule Verifier Separate from LLM Judge**: Prevents LLM sycophancy or hallucinated helpline numbers/SLAs from passing audit.
3. **Chapter-Level Continuation with Global Publication Gate**: Maximizes completed work during partial outages while strictly guaranteeing incomplete SOPs can never be published.
4. **Atomic JSON Checkpoint Files with SHA-256 Input Hashes**: Enables crash-safe resume and deterministic stale-checkpoint detection without heavy database locking.
5. **Pre-Generation RAG Abstention Gate**: Blocks generation when evidence is absent/low-confidence rather than trusting parametric LLM memory in a life-safety domain.
