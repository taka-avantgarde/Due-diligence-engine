# Atlas DDE (Due Diligence Engine) — Architecture, Governance & SSOT (`ATLAS.md`)

> **Single Source of Truth (SSOT)** for **Atlas DDE** (`taka-avantgarde/Due-diligence-engine`).  
> All human contributors, orchestrator agents, and executor agents MUST adhere strictly to this document.

---

## §1 Overview & Architecture

**Atlas DDE** (Due Diligence Engine) is a bank-grade, enterprise-ready software due diligence and M&A code audit platform. It combines static source-tree inspection, live site/infrastructure verification, AI-driven evaluation across 9 institutional dimensions, and cryptographic zero-retention data wiping.

| Metadata | Value |
|---|---|
| **Official Brand Name** | **Atlas DDE** (`Atlas DDE (Due Diligence Engine)`) |
| **Portfolio Category** | **OSS** (`Apache-2.0` Open Source Software — Header/Footer `OSS` category on `https://www.atlasassociates.io/`) |
| **Canonical Repository** | `https://github.com/taka-avantgarde/Due-diligence-engine` |
| **Website Showcase URL** | `https://www.atlasassociates.io/{locale}/due-diligence-engine/` (`src/lib/dde.ts`) |
| **Dedicated Website Update Project ID** | `afab5825-2982-4ba2-b3ab-c08f099e00a4` |

### Key Components

```
due_diligence_engine/
├── __init__.py          # Version SSOT (__version__)
├── api.py               # Shared Application API (Programmatic Audit Engine)
├── cli.py               # CLI entrypoint (dde prompt, dde audit, dde analyze, dde batch, dde sbom, dde mcp, dde purge)
├── config.py            # Model & Pricing SSOT (MODELS, PROVIDER_MODEL_COSTS, BYOK_DEFAULT_MODELS)
├── mcp_server.py        # Native Model Context Protocol (MCP) Server ("dde mcp")
├── maintenance.py       # SSOT consistency & release gate checker ("check --profile quick|release")
├── models.py            # Typed domain entities (AnalysisResult, ConsultingReport, DimensionScore)
├── ai/                  # Multi-provider LLM integrations (Claude, Gemini, ChatGPT/Astra) with store=False
├── analyze/             # Repository ingest, AST parsing, and SSRF-safe site verification (site_analyzer.py)
├── ingest/              # Secure data ingest, memory-backed tmpfs, and DOD 5220.22-M shredding
├── prompt/              # 9-dimension structured prompt generation & robust JSON response parsing
├── purge/               # DoD 5220.22-M 3-pass data wipe, Fernet encryption, ECDSA P-256 purge certificates
├── report/              # 24-page enterprise PDF generator (pdf_generator.py), HTML scorecard, 20-lang i18n
└── score/               # Monotonic 9-dimension scoring engine, grade boundaries, zero-false-positive filtering
```

- **Shared Application API (`api.py`)**: Core programmatic interface exposing `prepare_audit()`, `list_evidence()`, `read_evidence()`, `verify_sites()`, `validate_report()`, `render_report()`, `close_audit()`, `batch_audit()`, `compute_historical_delta()`, `generate_sbom()`, and `generate_sarif()`.
- **Native MCP Server (`mcp_server.py` / `dde mcp`)**: Standard Model Context Protocol server exposing 9 tools (`dde_prepare_audit`, `dde_list_evidence`, `dde_read_evidence`, `dde_verify_sites`, `dde_validate_report`, `dde_render_report`, `dde_close_audit`, `dde_batch_audit`, `dde_generate_sbom`) and resources (`dde://schemas/consulting/v1`, `dde://evidence/...`, `dde://report/...`).
- **CLI (`cli.py`)**: Direct terminal interface for human operators and script automation.
- **Maintenance (`maintenance.py`)**: Unified maintenance runner (`python -m due_diligence_engine.maintenance check --profile quick` or `--profile release`).

---

## §2 AI Model Split Policy (Orchestrator Argon × Orchestrator Carbon — Gemini 4 / 3.8 Flash Periodic Table)

To ensure supreme software engineering quality, rigorous peer review, and zero-defect execution (Claude development agents are not used; global model governance in `~/.gemini/GEMINI.md` and `~/.agents/skills/atlas-council/atlas-policy-core.mjs` is the top-level SSOT):

| Role / Phase | Assigned Model(s) | Reasoning Effort | Responsibility |
|---|---|---|---|
| **Stage 1: Planning / Analysis / Investigation / Bug Resolution / Audit** | **Orchestrator (Argon)** (`gemini-pro-orchestrator-argon`) **[Primary]**<br>+ **Antigravity Gemini 4 Argon** (`gemini-4-argon-high`)<br>+ **Hydrogen** (`gemini-4-hydrogen-xhigh` / `medium` / `low`) | `orchestrator` / `high` / `xhigh` / `medium` | Holistic codebase analysis, root-cause bug investigation, master contract planning (`Orchestrator (Argon)` `gemini-pro-orchestrator-argon`), single-session architecture (`Argon High`), fast codebase scouting (`Hydrogen medium/low`), $O(N^2)\to O(1)$ complexity analysis (`Hydrogen xhigh`), and clean-room verification (`Orchestrator (Argon)` / `Argon High` × `Hydrogen XHigh`). |
| **Stage 2: Implementation (Structural & Cross-Layer)** | **Orchestrator (Carbon)** (`gemini-pro-orchestrator`) **[Primary]**<br>+ **Carbon** (`gemini-4-carbon-high` / `gemini-4-carbon-medium`)<br>+ **Gemini 3.8 Flash** (`gemini-3.8-flash-low` / `gemini-3.8-flash-medium` / `gemini-3.8-flash-high`) | `orchestrator` / `low` / `medium` / `high` (conductor-selected) | High-speed, quota-efficient multi-file implementation (`Orchestrator (Carbon)` `gemini-pro-orchestrator`), structural refactoring (`Carbon high/medium`), and contract-bound module implementation (`Gemini 3.8 Flash low/medium/high`) using the optimal reasoning tier selected per task (`Argon High` / `Hydrogen XHigh` may also implement surgical bug fixes). |
| **Calendar Compatibility (JST)** | **Through 2026-11-08**: **Astra Ultra** (`gpt-6-astra`, `xhigh`) also permitted<br>**From 2026-11-09 onward**: **Orchestrator (`Argon` / `Carbon`) + Gemini 4 (`Argon` / `Carbon` / `Hydrogen`) + Gemini 3.8 Flash** (`low` / `medium` / `high`) **Only** | `orchestrator` / `xhigh` / `high` / `medium` / `low` | Full transition to Gemini-only multi-tier governance from 2026-11-09 JST onward (zero Claude, zero Codex/OpenAI after 2026-11-08, zero untiered legacy Flash usage). |

### Reasoning Effort Guidelines
- **`low`**: Minor mechanical edits, single-file typo fixes, documentation synchronization.
- **`medium`**: Standard multi-file feature additions, non-critical tests, template adjustments.
- **`high`**: Cryptographic routines, DoD wiping, authentication/SSRF security boundaries, billing/pricing SSOT, ReportLab typography, and multi-model arbitration.

---

## §3 Local Folder Zero-Proliferation Policy

1. **Work Only in Canonical Root**:  
   The canonical workspace is `/Users/takayukimiyano/StudioProjects/due-diligence-engine`.
2. **Zero Sibling Folders**:  
   Never create sibling or snapshot folders (such as `dde-fix`, `due-diligence-engine-backup`, `dde-snapshot-20261101`).
3. **No Unmanaged Subfolders**:  
   Do not introduce ad-hoc subdirectories. Work within existing package folders (`due_diligence_engine/`, `tests/`, `.agents/`, `scripts/`).
4. **Git Worktrees**:  
   Use worktrees only when strictly required for parallel task isolation, and cleanly remove them upon task completion.

---

## §4 SSOT Registry & Zero-Drift Invariants

The repository enforces strict mechanical invariants via `tests/test_zero_drift_invariants.py`:

| Domain | Single Source of Truth (SSOT) | Protected Targets / Invariants |
|---|---|---|
| **Version** | `due_diligence_engine/__init__.py` (`__version__`) | `pyproject.toml`, `cli.py` (`@click.version_option`), `report/generator.py` footer, all 20 READMEs (badge + footer), `scorecard.html`. |
| **Models & Pricing** | `due_diligence_engine/config.py` (`MODELS`, `PROVIDER_MODEL_COSTS`, `BYOK_DEFAULT_MODELS`) | `ai/providers.py` defaults, cost calculation routines, zero date-tagged legacy model IDs, zero unverified models. |
| **HTML Templates** | `due_diligence_engine/report/templates/scorecard.html` | Canonical HTML template. Byte-for-byte parity with legacy root `templates/scorecard.html`. |
| **Documentation** | Multilingual (20 Languages) | Every update must synchronize across all 20 READMEs (`README.md`, `README.ja.md`, `README.es.md`, `README.ar.md`, `README.fr.md`, `README.de.md`, `README.zh.md`, `README.zh-tw.md`, `README.ko.md`, `README.pt.md`, `README.it.md`, `README.nl.md`, `README.id.md`, `README.vi.md`, `README.th.md`, `README.hi.md`, `README.tr.md`, `README.pl.md`, `README.ru.md`, `README.sv.md`). Localized CLI flags and zero stale strings. |
| **PDF Dictionaries** | `due_diligence_engine/report/pdf_generator.py` & `i18n_packs.py` | Complete key parity across all 20 languages (`en`, `ja`, `es`, `fr`, `de`, `pt`, `nl`, `it`, `id`, `zh`, `zh-tw`, `ko`, `vi`, `th`, `ar`, `hi`, `tr`, `pl`, `ru`, `sv`) in `_PDF_I18N`, `_DIM_NAME_MAPS`, `_PDF_GRADE_REC`. |
| **Security Boundaries** | `analyze/site_analyzer.py`, `purge/secure_delete.py`, `ai/providers.py` | SSRF prevention (blocking RFC 6598 carrier-grade NAT & private IP ranges via `ip.is_global`), DoD 5220.22-M 3-pass wipe (`"r+b"`), Fernet encryption (`0o700`), ECDSA P-256 certs, fail-closed `store=False`. |
| **PDF Typography** | `due_diligence_engine/report/pdf_generator.py` | ReportLab 5.1 layout safety, `KeepInFrame` overflow prevention, Rust `python-bidi` for RTL (`ar`), Latin/digit `Helvetica` wrapping in `ar`/`th`, zero Japanese fallback leakage. |

---

## §5 Multi-Agent Handoff & Verification Gates

All task transitions between agents must pass through `scripts/agent_handoff.sh`.

### Verification Gate Commands
Before marking any order or task as done, the following gate commands must succeed with exit code `0`:
```bash
# 1. SSOT Consistency & Maintenance Check
python3 -m due_diligence_engine.maintenance check --profile quick

# 2. Comprehensive Test Suite (160+ tests)
.venv/bin/python -m pytest tests/ -q
```

### Agent Handoff Lifecycle
```
orchestrator:
  scripts/agent_handoff.sh new <type> <slug>     # Create new draft order
  scripts/agent_handoff.sh ready <id>             # Mechanical inspection -> status: ready
  scripts/agent_handoff.sh dispatch <id> --to <tool>

executor:
  scripts/agent_handoff.sh claim <id> --as <tool> # Lock order -> status: in_progress
  # Implement changes strictly according to order
  scripts/agent_handoff.sh verify <id>            # Run automated verification gates
  scripts/agent_handoff.sh done <id>              # Complete order & record results
  # If blocked:
  scripts/agent_handoff.sh handback <id> "reason" # Release lock & return to orchestrator
```
