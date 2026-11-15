"""Unit, SDK contract, and optional live integration tests for CorDoctor."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from openminion.modules.storage.runtime.sqlite import resolve_database_path

from cordoctor.engine import CorDoctorEngine, build_doctor_runtime_config
from cordoctor.memory_store import IncidentRunbookStore
from cordoctor.models import DiagnosticFinding, DoctorReport
from cordoctor.scenarios import SCENARIOS, materialize_scenario
from cordoctor.tools import (
    READ_ONLY_DIAGNOSTIC_TOOLS,
    REMEDIATION_TOOLS,
    analyze_workspace_config,
    apply_workspace_remediation,
    inspect_env_and_gitignore,
    redact_secrets,
    scan_runtime_logs,
)


def test_secret_redaction_masks_all_credential_patterns() -> None:
    raw = (
        "Authorization: Bearer super_secret_token_99999 and "
        "api_key=sk-abc1234567890def and cor_livekey987654321"
    )
    sanitized = redact_secrets(raw)
    assert "super_secret_token" not in sanitized
    assert "sk-abc1234567890def" not in sanitized
    assert "cor_livekey987654321" not in sanitized
    assert sanitized.count("[REDACTED_SECRET]") == 3


def test_openminion_tool_permission_contracts() -> None:
    for ro_tool in READ_ONLY_DIAGNOSTIC_TOOLS:
        decl = getattr(ro_tool, "tool_decl")
        assert decl.min_scope == "READ_ONLY"
        assert decl.idempotent is True

    for write_tool in REMEDIATION_TOOLS:
        decl = getattr(write_tool, "tool_decl")
        assert decl.min_scope != "READ_ONLY"


@pytest.mark.parametrize("scenario_name", sorted(SCENARIOS.keys()))
def test_scenarios_detect_and_remediate_cleanly(
    scenario_name: str, tmp_path: Path
) -> None:
    ws = materialize_scenario(scenario_name, tmp_path / scenario_name)

    before = analyze_workspace_config(str(ws))
    assert before["status"] == "ok"
    assert before["issue_count"] >= 2

    env_audit = json.loads(inspect_env_and_gitignore(str(ws)))
    logs_audit = json.loads(scan_runtime_logs(str(ws)))
    assert logs_audit["match_count"] >= 2

    fix_codes = [item["remediation_code"] for item in before["detected_issues"]]
    for item in env_audit["detected_issues"]:
        fix_codes.append(item["remediation_code"])

    rem_result = json.loads(
        apply_workspace_remediation(str(ws), ",".join(dict.fromkeys(fix_codes)))
    )
    assert rem_result["ok"] is True
    assert (ws / "agents.json.bak").is_file()

    after = analyze_workspace_config(str(ws))
    assert after["issue_count"] == 0, f"Remaining issues: {after['detected_issues']}"

    after_env = json.loads(inspect_env_and_gitignore(str(ws)))
    assert after_env["detected_issues"] == []


def test_memory_bundle_runbook_roundtrip_and_matching(tmp_path: Path) -> None:
    store = IncidentRunbookStore(tmp_path / "incident_memory_bundle.json")
    report = DoctorReport(
        incident_title="Cortensor Session Missing",
        overall_status="critical",
        cortensor_readiness="Blocked",
        root_cause_summary="session_id=0 in completion mode",
        findings=[
            DiagnosticFinding(
                code="CORTENSOR_SESSION_MISSING",
                severity="critical",
                component="providers.cortensor.session_id",
                evidence="session_id=0",
                remediation_code="fix_cortensor_session",
                explanation="Completion mode needs positive session ID",
            )
        ],
        recommended_fix_codes=["fix_cortensor_session"],
    )
    rb_id = store.record_resolution(
        report=report,
        applied_fixes=["fix_cortensor_session"],
        verified=True,
        session_id="test-session-1",
    )
    assert rb_id.startswith("rb-")

    matched = store.find_matching_runbook({"CORTENSOR_SESSION_MISSING"})
    assert matched is not None
    assert matched["runbook_id"] == rb_id
    assert matched["verified"] is True


def test_openminion_0_1_22_empty_storage_path_resolves_to_directory_bug(
    tmp_path: Path,
) -> None:
    """Empirical proof of OpenMinion 0.1.22 storage.path='' footgun documented in BUILDING_BLOCKS_TESTED.md."""
    env = {
        "OPENMINION_HOME": str(tmp_path),
        "OPENMINION_DATA_ROOT": str(tmp_path / ".openminion"),
    }
    bad_resolved = resolve_database_path("", env=env)
    assert bad_resolved == (tmp_path / ".openminion").resolve()

    good_resolved = resolve_database_path("state/openminion.db", env=env)
    assert good_resolved == (tmp_path / ".openminion" / "state" / "openminion.db").resolve()


def test_build_doctor_runtime_config_has_no_plaintext_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "sk-never-write-me-to-disk")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "test-model")
    cfg_path, agent_id = build_doctor_runtime_config(tmp_path)
    raw = cfg_path.read_text(encoding="utf-8")
    assert "sk-never-write-me-to-disk" not in raw
    assert agent_id == "cordoctor"


@pytest.mark.live
def test_live_end_to_end_cordoctor_heal(tmp_path: Path) -> None:
    if not (
        os.environ.get("OPENAI_COMPATIBLE_API_KEY")
        or os.environ.get("CORTENSOR_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
    ):
        pytest.skip("No live LLM API key configured in environment")

    ws = materialize_scenario("cortensor-router-broken", tmp_path / "broken-ws")
    with CorDoctorEngine(runtime_root=tmp_path / "rt") as engine:
        outcome = engine.run_workflow(ws, heal=True, approval_mode="allow_once")
        assert outcome.remediation_executed is True
        assert outcome.verification is not None
        assert outcome.verification.resolved is True
        assert outcome.saved_runbook_id is not None
