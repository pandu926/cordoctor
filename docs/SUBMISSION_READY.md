# Cortensor Hackathon #5 — Ready-to-Submit Package (`CorDoctor`)

This file contains copy-pasteable text for both your **DoraHacks BUIDL** submission and the **Hackathon #5 Submission Pull Request**.

---

## 1. Key Live Links

- **Public Source Repository:** https://github.com/pandu926/cordoctor
- **1–5 Minute Demo Video (`1m54s`, 1080p Narrated MP4):**
  - Direct MP4: https://github.com/pandu926/cordoctor/releases/download/v0.1.0/cordoctor_demo.mp4
  - GitHub Release (`v0.1.0`): https://github.com/pandu926/cordoctor/releases/tag/v0.1.0
- **OpenMinion Fork (Starred & Cloned):** https://github.com/pandu926/openminion
- **Building Blocks Tested:** https://github.com/pandu926/cordoctor/blob/main/docs/BUILDING_BLOCKS_TESTED.md
- **What We Learned (Product Feedback):** https://github.com/pandu926/cordoctor/blob/main/docs/WHAT_WE_LEARNED.md
- **Upstream Bug Report (Bonus — Confirmed by Maintainer):** https://github.com/openminion/openminion/issues/766
- **Upstream Fix PR (Bonus — Submitted to `dev`):** https://github.com/openminion/openminion/pull/771

---

## 2. DoraHacks BUIDL Form Fields

- **Project Name:** `CorDoctor`
- **Tagline:** Cortensor & OpenMinion Runtime Diagnostics + Approval-Gated Remediation Agent built on OpenMinion 0.1 SDK
- **GitHub Link:** `https://github.com/pandu926/cordoctor`
- **Demo Video Link:** `https://github.com/pandu926/cordoctor/releases/download/v0.1.0/cordoctor_demo.mp4`
- **Track / Tags:** `OpenMinion 0.1 Python SDK`, `Cortensor`, `Agentic Diagnostics`, `Developer Tooling`

### Project Description (Copy-Paste Markdown)

**CorDoctor** is a local-first runtime diagnostics and approval-gated remediation agent built natively on the **OpenMinion `0.1` Python SDK (`openminion==0.1.22`)** for **Cortensor Network** and **OpenMinion** builders.

#### Problem Solved
Builders wiring OpenMinion `0.1.x` to Cortensor Router (`/api/v2/completions`), Cortensor Portal (`/v1`), or OpenAI-compatible backends routinely hit subtle operational failures:
- Cortensor completion `session_id: 0` mismatches between `.env` and `agents.json`, or `EMPTY_URN_CONTENT` off-chain payload timeouts.
- Insufficient `timeout_seconds` headroom (`< precommit_timeout_seconds + 60`) or `gateway.api_turn_timeout_seconds` expiring mid-turn across multi-call `BrainRunner` turns.
- Host-specific `/Users/...` paths written by `openminion setup`, or `storage.path: ""` crashing `RecordStoreSQLite` with `sqlite3.OperationalError: unable to open database file` (reported upstream as `OpenMinion/openminion#766`).
- Plaintext `api_key` values committed in `agents.json` or unignored `.env` files.

#### OpenMinion `0.1` SDK Workflow
1. **Shared Runtime (`APIRuntime`):** Boots once via `APIRuntime.from_config_path()` and also exposes `runtime_posture()`, `capability_report()`, `tool_inventory_report()`, and `submit_turn()` -> `RuntimeTurnHandle.stream()`.
2. **Stage 1 — Read-Only Inspection (`Agent.run_stream` + `@tool(min_scope="READ_ONLY", idempotent=True)`):** Runs automatic read-only workspace, `.env`, log, and endpoint probes without confirmation prompts while redacting secrets.
3. **Stage 2 — Bounded Delegation (`subagent`):** Spawns `cortensor_security_auditor` with `timeout_seconds` and typed Pydantic `SecurityAuditSummary` output.
4. **Stage 3 — Typed Synthesis & Portable Memory (`Agent(output_type=DoctorReport)` + `MemoryBundle`):** Produces a validated `DoctorReport` in the shared `session_id` and matches incident fingerprints against saved `MemoryBundle` runbooks.
5. **Stage 4a — Approval-Gated Remediation (`approval_callback` / `action_policy`):** Invokes write-gated `@tool` `apply_workspace_remediation`, which pauses at OpenMinion's policy gate (`allow_once` vs `deny`), creates `.bak` backups, and heals `agents.json`, `.env`, and `.gitignore`.
6. **Stage 4b — Same-Session Verification & Runbook Persistence:** Re-verifies zero blocking issues in the same `session_id` (`VerificationReport`) and exports an updated `MemoryBundle`.

#### Submission Checklist Links
- **Repository & Setup Guide:** https://github.com/pandu926/cordoctor
- **1m 54s Demo Video (Real Model-Backed Run):** https://github.com/pandu926/cordoctor/releases/download/v0.1.0/cordoctor_demo.mp4
- **Building Blocks Tested:** https://github.com/pandu926/cordoctor/blob/main/docs/BUILDING_BLOCKS_TESTED.md
- **What We Learned:** https://github.com/pandu926/cordoctor/blob/main/docs/WHAT_WE_LEARNED.md
- **Live Sanitized Run Evidence:** https://github.com/pandu926/cordoctor/tree/main/evidence
- **Upstream Bug Report & Fix PR (Bonus):** Issue https://github.com/openminion/openminion/issues/766 · Fix PR https://github.com/openminion/openminion/pull/771

---

## 3. Hackathon #5 Submission PR Body Template

Use this template when opening your submission PR to the dedicated Cortensor Hackathon #5 repository:

```markdown
# Cortensor Hackathon #5 Submission: CorDoctor

## Overview
**CorDoctor** is a local-first diagnostic and approval-gated remediation agent for Cortensor & OpenMinion builders, built natively on `openminion==0.1.22`.

## Submission Checklist
- **Public Repository & README:** https://github.com/pandu926/cordoctor
- **OpenMinion SDK Workflow Explanation:** https://github.com/pandu926/cordoctor#openminion-01-sdk-architecture--workflow
- **Working Examples & Sanitized Live Evidence:**
  - `cordoctor demo --scenario cortensor-router-broken --approval allow_once` -> [`evidence/demo_cortensor_router_run.json`](https://github.com/pandu926/cordoctor/blob/main/evidence/demo_cortensor_router_run.json)
  - Recurring `MemoryBundle` match (`rb-895e60f6`) -> [`evidence/demo_recurring_memory_match.json`](https://github.com/pandu926/cordoctor/blob/main/evidence/demo_recurring_memory_match.json)
  - Policy denial (`--approval deny`) -> [`evidence/demo_policy_denied_run.json`](https://github.com/pandu926/cordoctor/blob/main/evidence/demo_policy_denied_run.json)
  - `APIRuntime.submit_turn()` stream probe -> [`evidence/runtime_xray_probe.json`](https://github.com/pandu926/cordoctor/blob/main/evidence/runtime_xray_probe.json)
- **Demo Video (1m 54s, 1080p):** https://github.com/pandu926/cordoctor/releases/download/v0.1.0/cordoctor_demo.mp4 (Release: https://github.com/pandu926/cordoctor/releases/tag/v0.1.0)
- **Building Blocks Tested:** https://github.com/pandu926/cordoctor/blob/main/docs/BUILDING_BLOCKS_TESTED.md
- **What We Learned:** https://github.com/pandu926/cordoctor/blob/main/docs/WHAT_WE_LEARNED.md
- **Bonus — Maintainer-Confirmed Upstream Bug Report & Fix PR:** Issue https://github.com/openminion/openminion/issues/766 · Fix PR https://github.com/openminion/openminion/pull/771 (acknowledged in scope on `dev` and submitted with config-to-storage bootstrap regression tests)
```
