"""CorDoctor orchestration engine built natively on the OpenMinion 0.1 Python SDK."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import time
from typing import Any, Callable
from uuid import uuid4

from openminion import (
    APIRuntime,
    Agent,
    AgentOutputValidationError,
    ProviderError,
    TurnTimeoutError,
    subagent,
)
from openminion.api import TurnChunk, TurnResponse

from cordoctor.memory_store import IncidentRunbookStore
from cordoctor.models import (
    DiagnosticFinding,
    DoctorReport,
    SecurityAuditSummary,
    VerificationReport,
)
from cordoctor.tools import (
    READ_ONLY_DIAGNOSTIC_TOOLS,
    REMEDIATION_TOOLS,
    analyze_workspace_config,
    inspect_workspace_bundle,
    redact_secrets,
)

ApprovalMode = str  # "allow_once" | "deny" | "ask"


@dataclass
class TurnMetric:
    """Telemetry captured from one OpenMinion SDK turn."""

    stage: str
    run_id: str | None
    session_id: str | None
    thread_id: str | None
    duration_ms: int
    llm_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int


@dataclass
class WorkflowOutcome:
    """Complete result of a CorDoctor diagnostic/remediation run."""

    workspace_dir: str
    session_id: str
    evidence_summary: str
    security_audit: SecurityAuditSummary
    report: DoctorReport
    approval_mode: str
    approval_events: list[dict[str, Any]] = field(default_factory=list)
    remediation_executed: bool = False
    remediation_reply: str = ""
    verification: VerificationReport | None = None
    saved_runbook_id: str | None = None
    metrics: list[TurnMetric] = field(default_factory=list)
    progress_events_count: int = 0


def build_doctor_runtime_config(
    runtime_dir: Path,
    *,
    provider_preset: str = "auto",
) -> tuple[Path, str]:
    """Build an isolated, secret-free OpenMinion config file for CorDoctor's own runtime.

    Credentials remain strictly in environment variables via ``api_key_env``.
    """
    runtime_dir.mkdir(parents=True, exist_ok=True)
    template_path = Path(__file__).resolve().parents[2] / "configs" / "agents.example.json"
    cfg = json.loads(template_path.read_text(encoding="utf-8"))

    # Select active provider from environment or explicit preset
    use_cortensor_router = provider_preset == "cortensor-router" or (
        provider_preset == "auto"
        and os.environ.get("CORTENSOR_API_MODE", "").lower() == "cortensor_completion"
    )
    use_cortensor_portal = provider_preset == "cortensor-portal" or (
        provider_preset == "auto"
        and bool(os.environ.get("CORTENSOR_API_KEY", "").strip())
        and not os.environ.get("OPENAI_COMPATIBLE_API_KEY", "").strip()
    )

    if use_cortensor_router:
        agent_id = "cordoctor-cortensor-router"
        if url := os.environ.get("CORTENSOR_API_URL", "").strip():
            cfg["providers"]["cortensor"]["base_url"] = url
        if model := os.environ.get("CORTENSOR_MODEL", "").strip():
            cfg["providers"]["cortensor"]["model"] = model
    elif use_cortensor_portal:
        agent_id = "cordoctor-cortensor-portal"
        portal_url = os.environ.get("CORTENSOR_API_URL", "https://api.cortensor.app/v1").strip()
        portal_model = os.environ.get("CORTENSOR_MODEL", "oss-20b").strip()
        conn = cfg["agents"]["cordoctor-cortensor-portal"]["model_connections"]["cortensor-portal"]
        conn["models"] = [portal_model]
        conn["provider_config_overrides"]["base_url"] = portal_url
    else:
        agent_id = "cordoctor"
        base_url = os.environ.get(
            "OPENAI_COMPATIBLE_BASE_URL", "https://api.openai.com/v1"
        ).strip()
        model = os.environ.get("OPENAI_COMPATIBLE_MODEL", "gpt-4.1-mini").strip()
        key_env = (
            "OPENAI_COMPATIBLE_API_KEY"
            if os.environ.get("OPENAI_COMPATIBLE_API_KEY", "").strip()
            else "OPENAI_API_KEY"
        )
        cfg["providers"]["openai"]["base_url"] = base_url
        cfg["providers"]["openai"]["model"] = model
        cfg["providers"]["openai"]["api_key_env"] = key_env
        cfg["providers"]["openai"]["api_key"] = ""

    cfg["default_agent"] = agent_id
    cfg["storage"]["path"] = "state/openminion.db"

    out_path = runtime_dir / "cordoctor_agents.json"
    out_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return out_path, agent_id


def _record_metric(stage: str, result: Any, fallback_ms: int) -> TurnMetric:
    stats = getattr(result, "stats", {}) or {}
    return TurnMetric(
        stage=stage,
        run_id=getattr(result, "run_id", None),
        session_id=getattr(result, "session_id", None),
        thread_id=getattr(result, "thread_id", None),
        duration_ms=int(stats.get("duration_ms") or fallback_ms),
        llm_calls=int(stats.get("llm_calls") or 0),
        tool_calls=int(stats.get("tool_calls") or 0),
        input_tokens=int(stats.get("input_tokens") or 0),
        output_tokens=int(stats.get("output_tokens") or 0),
    )


class CorDoctorEngine:
    """Multi-stage diagnostic & approval-gated remediation workflow on OpenMinion 0.1."""

    def __init__(
        self,
        *,
        runtime_root: str | Path,
        memory_bundle_path: str | Path | None = None,
        provider_preset: str = "auto",
        turn_timeout_seconds: float = 120.0,
    ) -> None:
        self.runtime_root = Path(runtime_root).expanduser().resolve()
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        os.environ["OPENMINION_HOME"] = str(self.runtime_root)
        os.environ["OPENMINION_DATA_ROOT"] = str(self.runtime_root / ".openminion")

        self.config_path, self.agent_id = build_doctor_runtime_config(
            self.runtime_root, provider_preset=provider_preset
        )
        self.memory_store = IncidentRunbookStore(
            memory_bundle_path or (self.runtime_root / "incident_memory_bundle.json")
        )
        self.turn_timeout_seconds = turn_timeout_seconds
        self.runtime = APIRuntime.from_config_path(str(self.config_path))

    def close(self) -> None:
        self.runtime.close()

    def __enter__(self) -> "CorDoctorEngine":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def runtime_xray(self, *, run_stream_probe: bool = False) -> dict[str, Any]:
        """Inspect OpenMinion APIRuntime posture, capabilities, tools, and optional RuntimeTurnHandle stream."""
        posture = self.runtime.runtime_posture(agent_id=self.agent_id)
        capabilities = self.runtime.capability_report(agent_id=self.agent_id)
        tools_inventory = self.runtime.tool_inventory_report(readiness=True)

        report: dict[str, Any] = {
            "agent_id": self.agent_id,
            "config_path": str(self.config_path),
            "canonical_turn_path": posture.get("canonical_turn_path"),
            "registered_tool_count": len(tools_inventory),
            "sample_tools": [t.get("name") for t in tools_inventory[:8]],
            "capability_keys": sorted(capabilities.keys()),
        }

        if run_stream_probe:
            handle = self.runtime.submit_turn(
                payload={
                    "message": "Reply with one sentence confirming CorDoctor RuntimeTurnHandle stream is operational.",
                    "agent_id": self.agent_id,
                    "session_id": f"xray-{uuid4().hex[:8]}",
                    "timeout_seconds": self.turn_timeout_seconds,
                    "deliver": False,
                }
            )
            chunk_kinds: list[str] = []
            for chunk in handle.stream():
                if isinstance(chunk, TurnChunk):
                    chunk_kinds.append(chunk.kind)
            turn_resp: TurnResponse = handle.result(timeout_s=self.turn_timeout_seconds)
            report["submitted_turn_probe"] = {
                "chunk_count": len(chunk_kinds),
                "chunk_kinds": sorted(set(chunk_kinds)),
                "final_text": turn_resp.final_text,
            }
        return report

    def run_workflow(
        self,
        workspace_dir: str | Path,
        *,
        heal: bool = False,
        approval_mode: ApprovalMode = "deny",
        interactive_approver: Callable[[str, dict[str, Any], str], bool] | None = None,
        on_stage: Callable[[str], None] | None = None,
    ) -> WorkflowOutcome:
        """Execute the full CorDoctor workflow on workspace_dir."""
        target_ws = str(Path(workspace_dir).expanduser().resolve())
        session_id = f"cordoctor-{uuid4().hex[:8]}"
        metrics: list[TurnMetric] = []
        progress_count = 0

        def _notify(msg: str) -> None:
            if on_stage is not None:
                on_stage(msg)

        def _on_delta(_event: object) -> None:
            nonlocal progress_count
            progress_count += 1

        # Check MemoryBundle for recurring symptom signatures
        static_preview = analyze_workspace_config(target_ws)
        preview_codes = {
            item["code"] for item in static_preview.get("detected_issues", [])
        }
        matched_runbook = self.memory_store.find_matching_runbook(preview_codes)
        matched_id = matched_runbook["runbook_id"] if matched_runbook else None

        # ------------------------------------------------------------------
        # Stage 1: Read-Only Tool Inspection via Agent.run_stream()
        # ------------------------------------------------------------------
        _notify("Stage 1/4: Running read-only diagnostic @tool via Agent.run_stream()...")
        t0 = time.perf_counter()
        with Agent(
            runtime=self.runtime,
            agent_id=self.agent_id,
            name="cordoctor_inspector",
            instructions=(
                "Call inspect_workspace_bundle once with the given workspace_dir "
                "and concisely list every detected issue code, .gitignore/.env status, and log error."
            ),
            tools=[inspect_workspace_bundle],
            forced_tools=["inspect_workspace_bundle"],
            session_id=session_id,
        ) as inspector:
            evidence_res = inspector.run_stream(
                f"Call inspect_workspace_bundle(workspace_dir={target_ws!r}) and report the findings.",
                on_delta=_on_delta,
                timeout_seconds=self.turn_timeout_seconds,
            )
            metrics.append(
                _record_metric(
                    "1_readonly_inspection",
                    evidence_res,
                    int((time.perf_counter() - t0) * 1000),
                )
            )

            # --------------------------------------------------------------
            # Stage 2: Bounded Specialist Subagent Delegation
            # --------------------------------------------------------------
            _notify("Stage 2/4: Delegating security & policy audit to bounded subagent()...")
            t1 = time.perf_counter()
            sec_schema_hint = json.dumps(SecurityAuditSummary.model_json_schema())
            sec_specialist = subagent(
                inspector,
                name="cortensor_security_auditor",
                instructions=(
                    "You are a bounded security auditor subagent. Return ONLY a raw JSON object "
                    "matching the requested schema without markdown fences."
                ),
                output_type=SecurityAuditSummary,
                timeout_seconds=int(self.turn_timeout_seconds),
            )
            try:
                sec_res = sec_specialist.run(
                    "Audit this sanitized workspace diagnostic summary for credential leaks, "
                    ".gitignore gaps, and channel/policy risks. Return ONLY valid JSON matching "
                    f"this JSON schema: {sec_schema_hint}\n\nEvidence:\n{redact_secrets(evidence_res.text)}"
                )
                security_audit = sec_res.output
                metrics.append(
                    _record_metric(
                        "2_subagent_security_audit",
                        sec_res,
                        int((time.perf_counter() - t1) * 1000),
                    )
                )
            except AgentOutputValidationError:
                security_audit = SecurityAuditSummary(
                    secret_hygiene_ok="PLAINTEXT_API_KEY" not in preview_codes,
                    policy_posture="Fallback assessment after subagent prose formatting",
                    risk_items=sorted(preview_codes),
                )

        # ------------------------------------------------------------------
        # Stage 3: Structured Pydantic DoctorReport Synthesis (Same Session)
        # ------------------------------------------------------------------
        _notify("Stage 3/4: Synthesizing typed Pydantic DoctorReport in shared session...")
        t2 = time.perf_counter()
        report_schema = json.dumps(DoctorReport.model_json_schema())
        runbook_context = (
            f"Matched historical MemoryBundle runbook: {json.dumps(matched_runbook)}"
            if matched_runbook
            else "No prior matching MemoryBundle runbook."
        )
        with Agent(
            runtime=self.runtime,
            agent_id=self.agent_id,
            name="cordoctor_synthesizer",
            instructions=(
                "Return ONLY a single valid JSON object conforming strictly to the DoctorReport "
                "JSON schema. Do not wrap in prose."
            ),
            output_type=DoctorReport,
            session_id=session_id,
        ) as synthesizer:
            try:
                synth_res = synthesizer.run(
                    "Produce the final DoctorReport JSON for the inspected workspace.\n"
                    f"Schema: {report_schema}\n"
                    f"Inspector Findings: {redact_secrets(evidence_res.text)}\n"
                    f"Static Check Facts: {json.dumps(static_preview)}\n"
                    f"Security Subagent Audit: {security_audit.model_dump_json()}\n"
                    f"{runbook_context}\n"
                    f"Set matched_runbook_id to {json.dumps(matched_id)}."
                )
                doctor_report = synth_res.output
                metrics.append(
                    _record_metric(
                        "3_structured_report",
                        synth_res,
                        int((time.perf_counter() - t2) * 1000),
                    )
                )
            except AgentOutputValidationError:
                # Deterministic schema-safe fallback if provider prose corrupts JSON
                doctor_report = _fallback_doctor_report(static_preview, matched_id)

        outcome = WorkflowOutcome(
            workspace_dir=target_ws,
            session_id=session_id,
            evidence_summary=evidence_res.text,
            security_audit=security_audit,
            report=doctor_report,
            approval_mode=approval_mode,
            metrics=metrics,
            progress_events_count=progress_count,
        )

        if not heal or not doctor_report.recommended_fix_codes:
            return outcome

        # ------------------------------------------------------------------
        # Stage 4: Approval-Gated Write Remediation + Post-Fix Verification
        # ------------------------------------------------------------------
        _notify(
            f"Stage 4/4: Requesting write-gated remediation (policy approval_mode={approval_mode})..."
        )
        fix_csv = ",".join(doctor_report.recommended_fix_codes)
        approval_events: list[dict[str, Any]] = []

        def _approval_gate(tool_name: str, args: dict[str, Any], approval_id: str) -> bool:
            if tool_name != "apply_workspace_remediation":
                decision = False
            elif approval_mode == "allow_once":
                decision = len(approval_events) == 0
            elif approval_mode == "ask" and interactive_approver is not None:
                decision = interactive_approver(tool_name, args, approval_id)
            else:
                decision = False

            approval_events.append(
                {
                    "tool_name": tool_name,
                    "args": args,
                    "approval_id": approval_id,
                    "decision": "allow_once" if decision else "deny",
                }
            )
            return decision

        t3 = time.perf_counter()
        with Agent(
            runtime=self.runtime,
            agent_id=self.agent_id,
            name="cordoctor_remediator",
            instructions=(
                "Call apply_workspace_remediation exactly once with the provided workspace_dir "
                "and fix_codes_csv, then report what changed."
            ),
            tools=REMEDIATION_TOOLS,
            forced_tools=["apply_workspace_remediation"],
            session_id=session_id,
        ) as remediator:
            rem_res = remediator.run(
                f"Remediate workspace_dir={target_ws} with fix_codes_csv={fix_csv!r}.",
                approval_callback=_approval_gate,
                timeout_seconds=self.turn_timeout_seconds,
            )
            metrics.append(
                _record_metric(
                    "4a_approval_gated_remediation",
                    rem_res,
                    int((time.perf_counter() - t3) * 1000),
                )
            )

        outcome.approval_events = approval_events
        outcome.remediation_reply = rem_res.text
        was_denied = (
            rem_res.metadata.get("respond_kind") == "policy_confirmation_prompt"
            or not any(e["decision"] == "allow_once" for e in approval_events)
        )
        outcome.remediation_executed = not was_denied

        if outcome.remediation_executed:
            _notify("Verifying repaired workspace in the same OpenMinion session...")
            t4 = time.perf_counter()
            post_check = analyze_workspace_config(target_ws)
            ver_schema = json.dumps(VerificationReport.model_json_schema())
            with Agent(
                runtime=self.runtime,
                agent_id=self.agent_id,
                name="cordoctor_verifier",
                instructions=(
                    "Return ONLY a raw JSON object without markdown fences matching the "
                    "VerificationReport schema."
                ),
                output_type=VerificationReport,
                session_id=session_id,
            ) as verifier:
                try:
                    ver_res = verifier.run(
                        "Format this post-remediation inspection JSON into a VerificationReport JSON object "
                        'with exact keys "resolved" (boolean), "overall_status" ("healthy"|"degraded"|"critical"), '
                        '"remaining_issues" (array of strings), and "verification_summary" (string).\n'
                        f"Schema: {ver_schema}\n"
                        f"Inspection result: {json.dumps(post_check)}"
                    )
                    verification = ver_res.output
                    metrics.append(
                        _record_metric(
                            "4b_postfix_verification",
                            ver_res,
                            int((time.perf_counter() - t4) * 1000),
                        )
                    )
                except AgentOutputValidationError:
                    rem_issues = [i["code"] for i in post_check.get("detected_issues", [])]
                    verification = VerificationReport(
                        resolved=len(rem_issues) == 0,
                        overall_status="healthy" if not rem_issues else "degraded",
                        remaining_issues=rem_issues,
                        verification_summary="Post-fix deterministic check completed.",
                    )

            outcome.verification = verification
            outcome.saved_runbook_id = self.memory_store.record_resolution(
                report=doctor_report,
                applied_fixes=doctor_report.recommended_fix_codes,
                verified=verification.resolved,
                session_id=session_id,
            )

        return outcome


def _fallback_doctor_report(
    static_preview: dict[str, Any], matched_id: str | None
) -> DoctorReport:
    findings = [
        DiagnosticFinding(
            code=item["code"],
            severity=item["severity"],  # type: ignore[arg-type]
            component=item["component"],
            evidence=item["evidence"],
            remediation_code=item["remediation_code"],
            explanation=item.get("detail", item["evidence"]),
        )
        for item in static_preview.get("detected_issues", [])
    ]
    fix_codes = list(
        dict.fromkeys(
            f.remediation_code for f in findings if f.remediation_code != "manual"
        )
    )
    return DoctorReport(
        incident_title="Workspace Configuration & Runtime Readiness Issues",
        overall_status="critical" if findings else "healthy",
        cortensor_readiness="Requires configuration remediation" if findings else "Ready",
        root_cause_summary="Static and log diagnostics detected configuration/policy blockers.",
        findings=findings,
        recommended_fix_codes=fix_codes,
        matched_runbook_id=matched_id,
    )


__all__ = [
    "AgentOutputValidationError",
    "CorDoctorEngine",
    "ProviderError",
    "TurnMetric",
    "TurnTimeoutError",
    "WorkflowOutcome",
    "build_doctor_runtime_config",
]
