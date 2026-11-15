# Building Blocks Tested — CorDoctor on OpenMinion `0.1.22`

This document records every **OpenMinion `0.1.x` Python SDK** and CLI surface exercised while building and running **CorDoctor** (`v0.1.0`), distinguishing what worked cleanly from rough edges and reproducible bugs encountered in `openminion==0.1.22`.

---

## 1. Summary Matrix of OpenMinion Building Blocks Exercised

| Building Block | Public Symbol / CLI Surface Used | Where Used in `CorDoctor` | Verdict |
| :--- | :--- | :--- | :--- |
| **Application Runtime** | `APIRuntime.from_config_path()`, `runtime_posture()`, `capability_report()`, `tool_inventory_report()` | `src/cordoctor/engine.py` (`CorDoctorEngine`) | Worked reliably once `storage.path` is non-empty |
| **Declarative Agent & Streaming** | `Agent`, `Agent.run()`, `Agent.run_stream(on_delta=...)`, `AgentRunResult` | Stage 1 inspection, Stage 3 synthesis, Stage 4 remediation & verification | Worked reliably; multi-call turn overhead noted |
| **Submitted Turn Stream Handle** | `APIRuntime.submit_turn()`, `RuntimeTurnHandle.stream()`, `TurnChunk`, `TurnResponse` | `CorDoctorEngine.runtime_xray(run_stream_probe=True)` | Worked cleanly for typed chunk streaming |
| **Structured Tools & Scopes** | `@tool(min_scope="READ_ONLY", idempotent=True)` vs bare `@tool(...)` | `src/cordoctor/tools.py` (5 read-only tools + 1 write-gated remediation tool) | Worked as documented; policy distinction is crisp |
| **Permissions & Approval Gate** | `approval_callback`, `action_policy` (`allow_once` vs `deny`), `respond_kind="policy_confirmation_prompt"` | Stage 4 (`apply_workspace_remediation` human-in-the-loop gate) | Worked reliably both on allow and deny paths |
| **Delegation (`subagent`)** | `subagent(parent, name=..., instructions=..., output_type=..., timeout_seconds=...)` | Stage 2 (`cortensor_security_auditor` bounded specialist) | Worked cleanly after v0.1.20+ parent model inheritance |
| **Sessions & Continuity** | Shared `session_id` across multi-stage turns + isolated subagent runs | Shared `cordoctor-<id>` session across Stages 1, 3, 4a, 4b | Worked reliably (`SessionStore` on SQLite) |
| **Portable Memory** | `MemoryBundle`, `save_bundle`, `load_bundle`, `export_bundle`, `import_bundle` | `src/cordoctor/memory_store.py` (`IncidentRunbookStore`) | Worked cleanly; decoupled from live `memory_v2` store |
| **Structured Pydantic Output** | `Agent(..., output_type=DoctorReport \| SecurityAuditSummary \| VerificationReport)`, `AgentOutputValidationError` | Stages 2, 3, and 4b | Worked with explicit schema-in-prompt; 2 rough edges found |
| **Provider & Cortensor Presets** | `openai` (`custom-openai-compatible`), `cortensor-portal`, `cortensor-router`, `ProviderError`, `TurnTimeoutError` | `configs/agents.example.json`, `build_doctor_runtime_config()`, `cli.py` | OpenAI-compatible live runs succeeded; Cortensor probe gap found |
| **Diagnostics & Telemetry** | `AgentRunResult.stats` (`llm_calls`, `tool_calls`, `input_tokens`, `output_tokens`, `duration_ms`), `openminion doctor --json` | `TurnMetric` table in `cli.py` & `evidence/*.json` | Stats are accurate and useful; `doctor` has setup/env quirks |

---

## 2. What Worked Well

1. **Clear Read-Only vs Write-Gated `@tool` Enforcement:**
    Marking `inspect_workspace_bundle`, `inspect_openminion_config`, `inspect_env_and_gitignore`, `scan_runtime_logs`, and `probe_endpoint_health` with `@tool(min_scope="READ_ONLY", idempotent=True)` allowed automatic execution under the default `action_policy` (`allow_read_only_without_prompt: true`), while leaving `apply_workspace_remediation` without `READ_ONLY` deterministically triggered operator confirmation via `approval_callback(tool_name, args, approval_id)`. When denied (`False`), the runtime safely prevented execution and surfaced `metadata["respond_kind"] == "policy_confirmation_prompt"` (captured live in `evidence/demo_policy_denied_run.json`).
2. **One Shared `APIRuntime` Across Multiple Specialized `Agent` Contexts:**
    Sharing a single `APIRuntime` across inspector, security subagent, report synthesizer, approval-gated remediator, and verifier avoided repeated SQLite migration/bootstrap overhead while preserving run-scoped temporary `@tool` registration (`temporary_registration_scope()` in `Agent._run_once`).
3. **Balanced JSON Extraction in `Agent._coerce_output`:**
    Because the console/gateway channel prefixes assistant replies with `<agent_name>: ` (e.g. `cordoctor: {...}`), `Agent._coerce_output`'s fallback JSON object scanner proved essential—allowing `output_type=DoctorReport` to succeed despite the channel prefix.
4. **Rich Per-Turn Stats on `AgentRunResult.stats`:**
    Having `llm_calls`, `tool_calls`, `input_tokens`, `output_tokens`, and `duration_ms` directly on `AgentRunResult.stats` made per-stage observability trivial without needing an external OTLP collector.

---

## 3. Bugs & Rough Edges Found (With Reproduction Steps)

### Finding 1 (Bug): `storage.path = ""` in `agents.json` Crashes `APIRuntime.from_config_path()` with `sqlite3.OperationalError`
* **Affected Version:** `openminion==0.1.22` (`src/openminion/modules/storage/runtime/sqlite.py`, `resolve_database_path`)
* **Context:** In `agents.json`, nearly every optional path setting (`memory_root_path`, `telemetry_db_path`, `session_archive_root_path`, `identity.root`, `identity.db_path`, `daemon_log_file`) uses `""` (empty string) to mean *"resolve default path under `OPENMINION_DATA_ROOT`"*. Meanwhile, `openminion setup` writes an absolute machine-specific path (e.g., `/tmp/tmp.../openminion.db` or `/Users/dev/...`) into `storage.path`. When a developer clears `storage.path` to `""` to make `agents.json` portable for Git, startup crashes.
* **Steps to Reproduce:**
  ```python
  from openminion.modules.storage.runtime.sqlite import resolve_database_path

  # Expected: <data_root>/state/openminion.db (same as database_path=None)
  # Actual:   <data_root> (the directory itself!), causing sqlite3.connect() to fail
  path = resolve_database_path("", env={"OPENMINION_DATA_ROOT": "/tmp/om-data"})
  print(path)  # PosixPath('/tmp/om-data')
  ```
* **Root Cause:** `resolve_database_path` checks `if database_path is None:` instead of `if database_path is None or not str(database_path).strip():`. Because `Path("")` evaluates to `Path(".")`, `resolved_data_root / Path(".")` returns the directory `resolved_data_root`, and `RecordStoreSQLite` calls `sqlite3.connect("/tmp/om-data")`, raising `sqlite3.OperationalError: unable to open database file`.
* **Workaround in CorDoctor & Upstream Report:** Use relative `"storage": {"path": "state/openminion.db"}` (and `CorDoctor` now detects `STORAGE_EMPTY_PATH_BUG` + `NON_PORTABLE_STORAGE_PATH` and auto-heals both!). Covered by regression test `test_openminion_0_1_22_empty_storage_path_resolves_to_directory_bug` in `tests/test_cordoctor.py`, reported upstream as [`OpenMinion/openminion#766`](https://github.com/openminion/openminion/issues/766), and patched with unit tests on [`pandu926/openminion@fix/empty-storage-path-default`](https://github.com/pandu926/openminion/tree/fix/empty-storage-path-default).

---

### Finding 2 (Bug / UX Trap): `Agent(output_type=Model)` Never Sends Schema to the LLM and Masks Inner Pydantic Field Errors Behind Outer Prefix `ValidationError`
* **Affected Version:** `openminion==0.1.22` (`src/openminion/api/agent.py`, `_build_payload` & `_coerce_output`)
* **Steps to Reproduce:**
  1. Construct `Agent(instructions="Summarize diagnosis", tools=[my_tool], output_type=QuickVerdict)` without manually pasting `QuickVerdict.model_json_schema()` into the prompt.
  2. Call `agent.run("Diagnose router-alpha")`.
* **Expected Behavior:** Either `output_type`'s JSON schema is passed to the runtime/provider (`response_format` or system prompt contract), or when a JSON block is extracted from `"cordoctor: ```json\n{...}\n```"` and fails field validation, `AgentOutputValidationError` reports the *inner* Pydantic field mismatch.
* **Actual Behavior:**
  1. `_build_payload()` does not include `output_type` or its JSON schema at all, and after a tool call `BrainRunner`'s closure synthesis rewrites the answer into natural-language prose unless explicitly constrained.
  2. Even when the model returns `"cordoctor: ```json\n{\"wrong_key\": 1}\n```"`, line 260 runs `model_validate_json(text)` on the full string starting with `"cordoctor: "`, capturing `exc = Invalid JSON: expected value at line 1 column 1`. Line 269 then validates `stripped` (`{"wrong_key": 1}`), catches the inner `ValidationError` (which actually knows `severity: Field required`), **discards it with `pass`**, and re-raises the outer `Invalid JSON at line 1 column 1` error!
* **Workaround in CorDoctor:** Inject `Model.model_json_schema()` explicitly in synthesis prompts and run structured synthesis in a dedicated post-tool turn within the shared `session_id`.

---

### Finding 3 (Rough Edge): Multi-Call Turn Amplification (`3–8` LLM HTTP Requests per Single `Agent.run()`)
* **Observed Telemetry:** A single `Agent.run()` turn with 1 `READ_ONLY` `@tool` (`inspect_node_port`) triggered **7–8 sequential `POST /v1/chat/completions` calls** (`input_tokens=14,689`, `duration_ms=24,451` on a fast hosted endpoint) due to pre-turn fact extraction, tool-selection/planning, tool execution, and closure judging.
* **Impact on Builders:** Default `gateway.api_turn_timeout_seconds=45` (or slower decentralized/local models like Cortensor Router or Ollama) can hit `TurnTimeoutError` on a 1-tool turn. `CorDoctor` checks for aggressive gateway/Cortensor timeouts and raises `api_turn_timeout_seconds` to `>=120s`.

---

### Finding 4 (Runtime Planner Rough Edge): `complex_request_plan_policy` Can Preempt `forced_tools` With `"The task-condition update failed"`
* **Affected Version:** `openminion==0.1.22`
* **Observed Behavior:** In our initial live run (`session_id=cordoctor-39939851`), passing 4 read-only `@tool` functions (`tools=READ_ONLY_DIAGNOSTIC_TOOLS`, `forced_tools=["inspect_openminion_config"]`) with an open-ended prompt (`"Inspect workspace_dir=... thoroughly using your read-only diagnostic tools."`) caused `BrainRunner` to classify the turn as a complex multi-step plan (`llm_calls=3, tool_calls=0`) and abort tool execution with `"The task-condition update failed; the current task and its required conditions need to be restated."` Meanwhile, passing 1 focused composite `@tool` (`inspect_workspace_bundle`) with a direct imperative prompt executed `tool_calls=1` deterministically.
* **Workaround in CorDoctor:** Provide a unified `inspect_workspace_bundle` `@tool(min_scope="READ_ONLY", idempotent=True)` alongside granular tools and keep tool-turn prompts single-objective. Similarly, in `evidence/runtime_xray_probe.json`, asking `"confirming ... stream is operational"` triggered OpenMinion's freshness verifier (`"Missing live-data evidence for a freshness-sensitive answer"`), whereas phrasing Stage 4b as `"Format this post-remediation inspection JSON..."` avoided false-positive freshness refusals completely.

---

### Finding 5 (CLI Rough Edge): `openminion setup --no-chat` Leaves `openminion doctor` Warning About Missing Identity Bundle Root, and `--config` Position Differs Across Subcommands
* **Observed Behavior:**
  1. `openminion setup --config path/to/agents.json ...` fails with `error: unrecognized arguments: --config` because `--config` is a root parser flag (`openminion --config path/to/agents.json setup ...`), whereas `openminion mcp ... --config ...` accepts it on the subcommand.
  2. Immediately after `openminion --config cfg.json setup --provider custom-openai-compatible ... --no-chat`, running `openminion --config cfg.json doctor --json` reports `identity bundle root not found: .../.openminion/identity/agents/openminion`.
  3. In `openminion==0.1.22`, `probe_provider_session` in `src/openminion/services/health/probes.py` reads `config.providers.cortensor` directly without calling `resolve_cortensor_runtime_config(config)`, so `CORTENSOR_SESSION_ID` set via `.env` / environment is honored by `CortensorProvider` at runtime but flagged as missing by `openminion doctor` when `agents.json` has `session_id: 0`.
