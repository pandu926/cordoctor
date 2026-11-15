# CorDoctor — Cortensor & OpenMinion Runtime Diagnostics + Remediation Agent

[![CI](https://github.com/pandu926/cordoctor/actions/workflows/ci.yml/badge.svg)](https://github.com/pandu926/cordoctor/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![OpenMinion 0.1.22](https://img.shields.io/badge/OpenMinion_SDK-0.1.22-0ea5e9)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-green.svg)](LICENSE)

> **Cortensor Hackathon #5 Submission** · Built natively on the **OpenMinion `0.1` Python SDK (`openminion==0.1.22`)** · Apache-2.0 Licensed

**CorDoctor** is a local-first diagnostic and approval-gated remediation agent built for **Cortensor Network** and **OpenMinion** builders. When a developer's `agents.json`, `.env`, Cortensor Router/Portal session configuration, or runtime posture breaks, CorDoctor inspects the workspace with read-only `@tool` probes, delegates security/policy auditing to a bounded `subagent`, synthesizes a typed Pydantic `DoctorReport`, gates config repairs behind OpenMinion's human-in-the-loop `action_policy` approval callback (with automatic `.bak` backups), re-verifies the repaired workspace in the same durable `session_id`, and records resolved incidents into a portable `MemoryBundle`.

### Demo Video (1m 54s · 1080p Narrated Real Model-Backed Run)
- **Watch / Download MP4 (`cordoctor_demo.mp4`):** [https://github.com/pandu926/cordoctor/releases/download/v0.1.0/cordoctor_demo.mp4](https://github.com/pandu926/cordoctor/releases/download/v0.1.0/cordoctor_demo.mp4)
- **Release Page (`v0.1.0`):** [https://github.com/pandu926/cordoctor/releases/tag/v0.1.0](https://github.com/pandu926/cordoctor/releases/tag/v0.1.0)

---

## Why CorDoctor?

During **Cortensor Mainnet Full Alpha**, builders wiring OpenMinion `0.1.x` to **Cortensor Router** (`/api/v2/completions`), **Cortensor Portal** (`/v1`), or custom OpenAI-compatible models frequently hit subtle runtime blockers:
- **Cortensor completion session mismatches:** `session_id: 0` in `agents.json` while `CORTENSOR_SESSION_ID` is only in `.env` (which `openminion doctor` ignores in `0.1.22`), or `EMPTY_URN_CONTENT` miner off-chain payload timeouts.
- **Cortensor & Gateway timeout traps:** `timeout_seconds` lacking the required `>= 60s` headroom over `precommit_timeout_seconds`, or `gateway.api_turn_timeout_seconds` expiring mid-turn during multi-call `BrainRunner` execution.
- **Portability & SQLite startup crashes:** `openminion setup` baking host-specific `/Users/...` paths into `storage.path`, or `storage.path: ""` crashing `RecordStoreSQLite` with `sqlite3.OperationalError: unable to open database file`.
- **Credential & channel hygiene:** Plaintext `api_key` values accidentally committed in `agents.json`, unignored `.env` files, or mismatched `enabled_channels`.

CorDoctor turns diagnosing and fixing all of these into **one repeatable, inspectable OpenMinion workflow**.

---

## OpenMinion `0.1` SDK Architecture & Workflow

```mermaid
flowchart TD
    CLI["cordoctor CLI (diagnose | heal | demo | runtime-xray | memory)"] --> RT["Shared APIRuntime.from_config_path()"]
    RT --> S1["Stage 1: Agent.run_stream() + @tool(min_scope='READ_ONLY', idempotent=True)"]
    S1 --> S2["Stage 2: subagent(inspector, output_type=SecurityAuditSummary)"]
    S2 --> S3["Stage 3: Agent(output_type=DoctorReport, session_id=shared) + MemoryBundle Lookup"]
    S3 --> GATE{"Stage 4a: OpenMinion action_policy Approval Gate"}
    GATE -- "allow_once" --> FIX["Write-Gated @tool: apply_workspace_remediation (.bak backup + patch)"]
    GATE -- "deny" --> STOP["Safe Abort (respond_kind='policy_confirmation_prompt')"]
    FIX --> S4B["Stage 4b: Same-Session VerificationReport + Save MemoryBundle Runbook"]
```

### OpenMinion SDK Building Blocks Exercised
1. **`APIRuntime` (`openminion.APIRuntime`):** Single shared runtime instance across all stages, plus `runtime_posture()`, `capability_report()`, `tool_inventory_report()`, and `submit_turn()` -> `RuntimeTurnHandle.stream()` (`cordoctor runtime-xray --stream-probe`).
2. **Permission-Scoped `@tool`s (`openminion.tool`):**
   - *Read-Only Tools (`min_scope="READ_ONLY", idempotent=True`):* `inspect_workspace_bundle`, `inspect_openminion_config`, `inspect_env_and_gitignore`, `scan_runtime_logs`, `probe_endpoint_health` — run automatically without confirmation prompts.
   - *Write-Gated Tool (default write posture):* `apply_workspace_remediation` — pauses at OpenMinion's `action_policy` gate until approved (`allow_once`) or rejected (`deny`) via `approval_callback`.
3. **Bounded Delegation (`openminion.subagent`):** Spawns `cortensor_security_auditor` from the parent `Agent` with `timeout_seconds` and typed `SecurityAuditSummary` output.
4. **Durable Sessions & Portable Memory (`session_id` + `openminion.MemoryBundle`):** Maintains turn continuity across Stages 1–4b and persists verified incident runbooks via `MemoryBundle` (`save_bundle`, `load_bundle`, `export_bundle`, `import_bundle`).
5. **Typed Outputs & Error Contracts:** Uses Pydantic `output_type` (`DoctorReport`, `SecurityAuditSummary`, `VerificationReport`) and handles `AgentOutputValidationError`, `ProviderError`, and `TurnTimeoutError`.

---

## Quick Start & Reproducible Setup

### Requirements
- Python **3.11+** (tested on Python `3.12.3`)
- An API key for **Cortensor Portal / Router** or any **OpenAI-compatible** endpoint (OpenAI, OpenRouter, Gemini, Ollama, etc.)

### 1. Install
```bash
git clone https://github.com/pandu926/cordoctor.git
cd cordoctor
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e ".[dev]"
```

### 2. Configure Provider Credentials
Copy `.env.example` to `.env` (never committed to Git) and set your model endpoint:

```bash
cp .env.example .env
```

**Option A — OpenAI-Compatible Endpoint:**
```ini
OPENAI_COMPATIBLE_API_KEY=your-api-key
OPENAI_COMPATIBLE_BASE_URL=https://api.openai.com/v1
OPENAI_COMPATIBLE_MODEL=gpt-4.1-mini
```

**Option B — Cortensor Portal or Local Cortensor Router:**
```ini
CORTENSOR_API_KEY=your-cortensor-key
CORTENSOR_API_URL=https://api.cortensor.app/v1
CORTENSOR_MODEL=oss-20b
```

---

## Running Working Examples

### Example 1: One-Command End-to-End Live Demo (Materialize Broken Workspace → Diagnose → Approve → Heal → Verify)
CorDoctor ships with 3 realistic broken Cortensor/OpenMinion workspace fixtures (`cortensor-router-broken`, `secret-leak-and-storage-crash`, `portal-timeout-and-policy`):

```bash
# Runs the full live model-backed workflow with a single allow_once policy grant:
cordoctor demo --scenario cortensor-router-broken --approval allow_once --json-out evidence/latest_run.json

# Test policy denial (proves OpenMinion blocks write @tool when operator denies):
cordoctor demo --scenario secret-leak-and-storage-crash --approval deny

# Interactive human-in-the-loop terminal prompt:
cordoctor demo --scenario portal-timeout-and-policy --approval ask
```

### Example 2: Diagnose or Heal Any Real OpenMinion / Cortensor Project Directory
```bash
# Read-only diagnosis (zero file writes):
cordoctor diagnose /path/to/your/openminion-project

# Diagnose + interactive approval-gated fix + post-fix verification:
cordoctor heal /path/to/your/openminion-project --approval ask
```

### Example 3: Inspect OpenMinion Runtime Posture, Streamed `RuntimeTurnHandle`, & Saved `MemoryBundle`
```bash
cordoctor runtime-xray --stream-probe
cordoctor memory
```

### Run the Test Suite
```bash
# Deterministic offline unit + OpenMinion SDK contract tests:
pytest -m "not live" -v

# Full suite including live LLM end-to-end healing test:
pytest -v
```

---

## Hackathon #5 Submission Artifacts

| Checklist Requirement | Location in Repository |
| :--- | :--- |
| **OpenMinion SDK Workflow Explanation** | [README.md](#openminion-01-sdk-architecture--workflow) & [`src/cordoctor/engine.py`](src/cordoctor/engine.py) |
| **1–5 Minute Demo Video (`1m54s`, 1080p)** | [Release `v0.1.0`](https://github.com/pandu926/cordoctor/releases/tag/v0.1.0) · [Direct MP4 (`cordoctor_demo.mp4`)](https://github.com/pandu926/cordoctor/releases/download/v0.1.0/cordoctor_demo.mp4) |
| **Building Blocks Tested (What Worked vs What Broke)** | [`docs/BUILDING_BLOCKS_TESTED.md`](docs/BUILDING_BLOCKS_TESTED.md) |
| **What We Learned (Actionable Product & SDK Feedback)** | [`docs/WHAT_WE_LEARNED.md`](docs/WHAT_WE_LEARNED.md) |
| **Original Reproducible Bug Report & Ready Fix Branch** | Upstream Issue [`OpenMinion/openminion#766`](https://github.com/openminion/openminion/issues/766) · Fork Branch [`fix/empty-storage-path-default`](https://github.com/pandu926/openminion/tree/fix/empty-storage-path-default) · [`docs/UPSTREAM_BUG_REPORT_DRAFT.md`](docs/UPSTREAM_BUG_REPORT_DRAFT.md) |
| **Real Model-Backed Run Evidence (Sanitized JSON)** | [`evidence/demo_cortensor_router_run.json`](evidence/demo_cortensor_router_run.json) · [`evidence/demo_recurring_memory_match.json`](evidence/demo_recurring_memory_match.json) · [`evidence/demo_policy_denied_run.json`](evidence/demo_policy_denied_run.json) · [`evidence/runtime_xray_probe.json`](evidence/runtime_xray_probe.json) · [`evidence/incident_memory_bundle_snapshot.json`](evidence/incident_memory_bundle_snapshot.json) |
| **Automated Reproducible Tests** | [`tests/test_cordoctor.py`](tests/test_cordoctor.py) (`pytest -v`) |
| **Submission Copy-Paste Package (DoraHacks + PR)** | [`docs/SUBMISSION_READY.md`](docs/SUBMISSION_READY.md) |

---

## External Dependencies & Security Hygiene
- **Runtime dependencies:** `openminion>=0.1.22,<0.2.0`, `pydantic>=2.7.0`, `rich>=13.7.0` (dev: `pytest>=8.0.0`).
- **Secret safety:** All credentials are loaded strictly via environment variables (`api_key_env`). Tool outputs, log scanners, and saved evidence artifacts pass through `redact_secrets()` so API keys and bearer tokens never enter model context or public files.

## License
Licensed under the [Apache License 2.0](LICENSE).
