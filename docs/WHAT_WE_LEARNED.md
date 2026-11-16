# What We Learned — Actionable Product & SDK Feedback

Building **CorDoctor** on **OpenMinion `0.1.22`** against a live OpenAI-compatible inference backend and testing Cortensor Router/Portal configuration flows surfaced concrete, high-leverage improvements for the OpenMinion and Cortensor builder experience.

---

## 1. High-Priority SDK & Runtime Improvements

### 1.1 Treat Literal Empty `storage.path` (`""`) Like `None` (`DEFAULT_DATABASE_PATH`)
* **Problem:** `openminion setup` writes an absolute host path into `storage.path` (e.g. `/Users/alice/.openminion/state/openminion.db`). Builders naturally set `"storage": {"path": ""}` before committing `agents.json`—matching `"memory_root_path": ""` and `"telemetry_db_path": ""`—which currently crashes `APIRuntime.from_config_path()` with `sqlite3.OperationalError: unable to open database file`.
* **Actionable Fix:**
  1. In `src/openminion/modules/storage/runtime/sqlite.py` (`resolve_database_path`), treat the literal empty string identically to `None` while keeping valid filenames containing whitespace intact:
     ```python
     if database_path is None or database_path == "":
         candidate = resolved_data_root / DEFAULT_DATABASE_PATH
     ```
  2. Have `openminion setup` write `"path": "state/openminion.db"` (or `""`) when the database resides under default `OPENMINION_DATA_ROOT`, making generated `agents.json` files git-portable by default.

### 1.2 Wire `Agent(output_type=...)` Schema Into Turn Prompts & Preserve Inner `ValidationError`
* **Problem:** Developers coming from PydanticAI / OpenAI Agents SDK expect `Agent(output_type=MyModel)` to automatically instruct the model (or set `response_format`) and to survive tool-calling turns without `BrainRunner`'s closure step rewriting JSON into `<agent_name>: <prose>`. Furthermore, when `_extract_json_object(text)` finds a JSON dict that fails Pydantic field validation, `_coerce_output()` currently discards the inner field `ValidationError` and raises the outer `json_invalid` error caused by the `<agent_name>: ` prefix.
* **Actionable Fix:**
  1. In `Agent._coerce_output()`, if `stripped` is non-empty and `self.output_type.model_validate_json(stripped)` raises `inner_exc`, raise `AgentOutputValidationError(..., validation_error=inner_exc)` from `inner_exc` instead of falling back to the outer prefix error.
  2. Pass an optional `output_json_schema` field in `_build_payload()` so `BrainRunner`'s final response synthesizer preserves JSON conformance even after executing `@tool` calls.

### 1.3 Add a Lightweight "Fast-Path" Turn Mode for Bounded SDK Tool Agents
* **Problem:** A single `Agent.run()` call with one `@tool` currently performs **7–8 LLM round-trips** (~14.6k input tokens across fact-extraction, tool routing, execution, and closure verification). On higher-latency decentralized inference (such as **Cortensor Router** miners with precommit/commit/reveal stages or local Ollama models), 7–8 sequential LLM calls per turn multiplies end-to-end latency from ~15s to several minutes.
* **Actionable Fix:**
  * Expose an opt-in `turn_profile="direct"` (or honor `auto_fact_extraction=False` + skip redundant closure-judge calls when `forced_tools` or `<= 4` explicit `@tool` functions are supplied via the Python SDK), cutting a 1-tool SDK turn down to **2 LLM calls** (tool call → final answer).

---

## 2. Cortensor Builder Workflow Improvements

### 2.1 Align `openminion doctor` Probes With `resolve_cortensor_runtime_config()`
* **Problem:** Builders rightly keep environment-specific values (`CORTENSOR_API_URL`, `CORTENSOR_API_MODE`, `CORTENSOR_SESSION_ID`) in `.env` rather than hardcoding session IDs in committed `agents.json`. Ensuring health probes (`probe_provider_session` and `probe_provider_key`) evaluate the merged `resolve_cortensor_runtime_config(config)` eliminates false-negative `doctor` failures.

### 2.2 Built-In Cortensor Timeout Guardrails in `setup` and `doctor`
* **Observation:** `CortensorProvider` requires `timeout_seconds >= precommit_timeout_seconds + 60`, and multi-call `BrainRunner` turns also cross `gateway.api_turn_timeout_seconds` (`45s` default).
* **Recommendation:** Add a `provider.cortensor.timeout_budget` probe to `openminion doctor` warning whenever `gateway.api_turn_timeout_seconds < providers.cortensor.timeout_seconds` or `timeout_seconds < precommit_timeout_seconds + 60`.

### 2.3 Bridge `MemoryBundle` Directly Into `APIRuntime` / `Agent`
* **Observation:** `openminion.MemoryBundle` (`save_bundle`, `load_bundle`, `export_bundle`, `import_bundle`) is a clean, lightweight JSON portability primitive, whereas the runtime's internal `memory_v2` SQLite store operates separately. Providing `runtime.export_memory_bundle(namespace=...)` and `runtime.import_memory_bundle(bundle)` on `APIRuntime` would connect portable runbook/knowledge snapshots directly to live agent context retrieval.
