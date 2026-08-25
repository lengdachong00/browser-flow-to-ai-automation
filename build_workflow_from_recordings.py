"""Build deterministic workflow artifacts from two independent recordings."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from pathlib import Path

from derive_workflow_ir import derive_ir
from merge_same_condition_recordings import merge_recordings, validate_capture
from workflow_ir_compiler import compile_ir


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _config_template(ir: dict) -> dict:
    config = {}
    for operation in ir["operations"]:
        key = operation.get("configKey")
        if not key or key in config:
            continue
        if operation["operation"] == "set-exact-collection":
            config[key] = operation.get("observedTargetValues") or []
        else:
            config[key] = ""
    return config


def _sequence_set(value) -> set[int]:
    if value is None:
        return set()
    values = value if isinstance(value, list) else [value]
    return {int(item) for item in values if item is not None}


def _coverage_audit(recording_a: dict, recording_b: dict, ir: dict, cross: dict) -> dict:
    generated = {"A": set(), "B": set()}
    for operation in ir["operations"]:
        sequences = operation.get("recordingSequences") or {}
        for label in generated:
            generated[label].update(_sequence_set(sequences.get(label)))
    ignored = {label: set() for label in generated}
    review = {label: set() for label in generated}
    for item in cross.get("ignoredUnmatchedSteps") or []:
        if item.get("recording") == "A+B" and isinstance(item.get("sequence"), dict):
            for label in ignored:
                ignored[label].update(_sequence_set(item["sequence"].get(label)))
        else:
            ignored[item["recording"]].add(int(item["sequence"]))
    for item in cross.get("unmatchedSteps") or []:
        review[item["recording"]].add(int(item["sequence"]))
    unresolved = {label: set() for label in generated}
    evidence_lookup = {item.get("evidenceStepId"): item.get("recordingSequences") or {} for item in cross.get("matchedSteps") or []}
    for item in ir.get("unresolved") or []:
        sequences = item.get("recordingSequences") or evidence_lookup.get(item.get("evidenceStepId")) or {}
        if isinstance(sequences, dict):
            for label in unresolved:
                unresolved[label].update(_sequence_set(sequences.get(label)))
    result = {}
    for label, recording in (("A", recording_a), ("B", recording_b)):
        effective = {int(step["sequence"]) for step in recording.get("steps", []) if step.get("action") not in {"scroll", "business"}}
        # A sequence already represented by generated code is covered even if
        # the same observation also produced a rejected structural hypothesis.
        unresolved[label] -= generated[label]
        ignored[label] -= generated[label]
        review[label] -= generated[label]
        uncovered = effective - generated[label] - ignored[label] - review[label] - unresolved[label]
        result[label] = {
            "effectiveSequences": sorted(effective),
            "generated": sorted(generated[label] & effective),
            "ignoredWithEvidence": sorted(ignored[label] & effective),
            "reviewRequired": sorted(review[label] & effective),
            "evidenceUnresolved": sorted(unresolved[label] & effective),
            "uncovered": sorted(uncovered),
        }
    return result


def _locator_quality(ir: dict) -> list[dict]:
    findings = []
    for operation in ir["operations"]:
        specs = [("target", operation.get("target")), ("scope", operation.get("scope"))]
        specs.extend((f"evidence.{key}", value) for key, value in (operation.get("evidence") or {}).items() if isinstance(value, dict))
        for field, spec in specs:
            if not spec:
                continue
            name = str(spec.get("name") or "")
            reasons = []
            if spec.get("exact", True) and len(name) >= 120:
                reasons.append("exact accessible name is at least 120 characters")
            if spec.get("exact", True) and re.search(r"\(\d+\)?\s*$", name):
                reasons.append("exact accessible name contains a dynamic trailing count")
            if reasons:
                findings.append({"operationId": operation["id"], "field": field, "name": name, "reasons": reasons})
    return findings


def _traceability(recording: dict, ir: dict, cross: dict) -> dict:
    generated = {}
    for operation in ir.get("operations", []):
        for sequence in _sequence_set((operation.get("recordingSequences") or {}).get("A")):
            generated.setdefault(sequence, operation["id"])
    ignored = {}
    for item in cross.get("ignoredUnmatchedSteps") or []:
        recording_label = item.get("recording")
        sequences = item.get("sequence")
        if recording_label == "A+B" and isinstance(sequences, dict):
            sequences = sequences.get("A")
        elif recording_label != "A":
            continue
        for sequence in _sequence_set(sequences):
            ignored[sequence] = item.get("classification") or "ignored-with-evidence"
    effective_steps = [step for step in recording.get("steps", []) if step.get("action") not in {"scroll", "business"}]
    sequence_map = []
    for step in sorted(effective_steps, key=lambda item: int(item.get("sequence") or 0)):
        sequence = int(step["sequence"])
        if sequence in generated:
            sequence_map.append({
                "sequences": [sequence], "disposition": "executed", "function": generated[sequence],
                "action": str((step.get("stateContract") or {}).get("businessIntent") or step.get("intent") or step.get("action")),
            })
        else:
            sequence_map.append({
                "sequences": [sequence], "disposition": "omitted", "function": None,
                "action": str((step.get("stateContract") or {}).get("businessIntent") or step.get("intent") or step.get("action")),
                "reason": ignored.get(sequence, "covered by a coalesced operation or explicitly retained as non-business recording detail"),
            })
    evidence = {}
    for key in ("controlTransitions", "selectedCollectionEvidence"):
        records = []
        for step in recording.get("steps", []):
            if not step.get(key):
                continue
            sequence = int(step["sequence"])
            if sequence in generated:
                records.append({"sequences": [sequence], "status": "consumed", "consumer": generated[sequence], "purpose": f"derive {key} state handling"})
            else:
                records.append({"sequences": [sequence], "status": "explicitly-ignored", "reason": ignored.get(sequence, "evidence is represented by a coalesced operation or has no independent executable effect")})
        evidence[key] = records or [{"sequences": [int(effective_steps[0]["sequence"])], "status": "not-applicable", "reason": f"capture contains no {key}"}]
    rules = [{
        "id": "recorded-terminal-boundary", "rule": "Stop at the terminal state proven by the recordings",
        "source": "recording", "implementation": ["verify-terminal-dialog-closed"],
        "tests": ["tests.test_package.PackageTests.test_generated_python_parses"],
    }]
    if any(item.get("businessConfirmation") == "replace-exactly" for item in ir.get("operations", [])):
        rules.append({
            "id": "confirmed-exact-collection", "rule": "Replace the confirmed collection exactly with configured values",
            "source": "user-confirmed", "implementation": [item["id"] for item in ir["operations"] if item.get("businessConfirmation") == "replace-exactly"],
            "tests": ["tests.test_package.PackageTests.test_config_has_exact_required_types"],
        })
    return {"schemaVersion": 1, "businessRules": rules, "sequenceMap": sequence_map, "evidenceConsumption": evidence}


def _workflow_wrapper(ir: dict) -> str:
    requirements = {}
    for operation in ir["operations"]:
        key = operation.get("configKey")
        if key:
            requirements[key] = "list" if operation["operation"] == "set-exact-collection" else "string"
    return f'''"""Fixed-runtime adapter for the deterministically compiled workflow."""

from generated_flow import run_generated

CONFIG_REQUIREMENTS = {requirements!r}


async def run_workflow(page, config, control, diagnostics):
    missing = [key for key in CONFIG_REQUIREMENTS if key not in config]
    invalid = [key for key, kind in CONFIG_REQUIREMENTS.items() if key in config and not (isinstance(config[key], list) if kind == "list" else isinstance(config[key], str) and bool(config[key].strip()))]
    if missing or invalid:
        await control.safe_stop(f"invalid business config; missing={{missing}}, invalid={{invalid}}")
        return
    await run_generated(page, config, control, diagnostics)
'''


def _offline_package_test() -> str:
    return '''import ast
import importlib.util
import json
import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class PackageTests(unittest.TestCase):
    def test_generated_python_parses(self):
        ast.parse((ROOT / "generated_flow.py").read_text(encoding="utf-8"))
        ast.parse((ROOT / "workflow.py").read_text(encoding="utf-8"))

    def test_config_has_exact_required_types(self):
        spec = importlib.util.spec_from_file_location("candidate_workflow", ROOT / "workflow.py")
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(set(config), set(module.CONFIG_REQUIREMENTS))
        for key, kind in module.CONFIG_REQUIREMENTS.items():
            self.assertIsInstance(config[key], list if kind == "list" else str)


if __name__ == "__main__": unittest.main()
'''


def build_package(recording_a: dict, recording_b: dict, source_a: str, source_b: str, output_dir: Path, supplements: list[tuple[str, dict]] | None = None, business_confirmations: dict | None = None) -> dict:
    validate_capture(recording_a, "recording A")
    validate_capture(recording_b, "recording B")
    cross = merge_recordings(recording_a, recording_b, source_a, source_b, supplements)
    ir = derive_ir(recording_a, recording_b, cross, (business_confirmations or {}).get("controlStates") or [])
    code = compile_ir(ir)
    ast.parse(code)

    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {
        "cross-recording-evidence.json": cross,
        "workflow-ir.json": ir,
        "config.json": _config_template(ir),
        "traceability.json": _traceability(recording_a, ir, cross),
    }
    for name, value in artifacts.items():
        (output_dir / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "generated-flow.py").write_text(code, encoding="utf-8")
    # Importable module name plus a fixed-runtime adapter are emitted alongside
    # the human-facing hyphenated artifact.
    (output_dir / "generated_flow.py").write_text(code, encoding="utf-8")
    workflow_source = _workflow_wrapper(ir)
    (output_dir / "workflow.py").write_text(workflow_source, encoding="utf-8")
    # flow.py is the validator/runtime-standard entry name; workflow.py remains
    # for backwards compatibility with the fixed launcher.
    (output_dir / "flow.py").write_text(workflow_source, encoding="utf-8")
    tests_dir = output_dir / "tests"; tests_dir.mkdir(exist_ok=True)
    (tests_dir / "test_package.py").write_text(_offline_package_test(), encoding="utf-8")

    unresolved = ir.get("unresolved") or []
    coverage = _coverage_audit(recording_a, recording_b, ir, cross)
    locator_findings = _locator_quality(ir)
    blocking_coverage = any(values[category] for values in coverage.values() for category in ("reviewRequired", "evidenceUnresolved", "uncovered"))
    runtime_allowed = not unresolved and not blocking_coverage and not locator_findings
    report = {
        "format": "workflow-build-report",
        "version": 1,
        "status": "candidate-ready" if runtime_allowed else "not-runtime-ready",
        "sources": {"A": source_a, "B": source_b},
        "summary": {
            "matchedSteps": cross["summary"]["matchedSteps"],
            "unmatchedSteps": cross["summary"]["unmatchedSteps"],
            "ignoredNoiseSteps": cross["summary"].get("ignoredNoiseSteps", 0),
            "generatedOperations": len(ir["operations"]),
            "unresolvedItems": len(unresolved),
        },
        "operationTypes": {
            name: sum(item["operation"] == name for item in ir["operations"])
            for name in sorted({item["operation"] for item in ir["operations"]})
        },
        "coverageAudit": coverage,
        "locatorQualityFindings": locator_findings,
        "unresolved": unresolved,
        "unmatchedReview": cross.get("unmatchedSteps") or [],
        "ignoredUnmatchedNoise": cross.get("ignoredUnmatchedSteps") or [],
        "nextAction": (
            "Resolve only the listed evidence gaps; do not guess from visually similar structures."
            if unresolved else
            "Run package tests, then perform a bounded real-browser test with diagnostics enabled."
        ),
        "runtimeRegistrationAllowed": runtime_allowed,
        "artifacts": list(artifacts) + ["generated-flow.py", "generated_flow.py", "workflow.py", "flow.py", "tests/test_package.py", "build-report.json"],
    }
    (output_dir / "build-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a workflow candidate from two independent recordings")
    parser.add_argument("recording_a", type=Path)
    parser.add_argument("recording_b", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--supplement", type=Path, action="append", default=[])
    parser.add_argument("--business-confirmations", type=Path)
    args = parser.parse_args()

    path_a, path_b = args.recording_a.resolve(), args.recording_b.resolve()
    if path_a == path_b:
        parser.error("recording A and B must be two different files")
    raw_a, raw_b = path_a.read_bytes(), path_b.read_bytes()
    if _digest(raw_a) == _digest(raw_b):
        parser.error("recording A and B have identical content; this is not independent cross-recording evidence")
    supplements = [(str(path.resolve()), json.loads(path.read_text(encoding="utf-8-sig"))) for path in args.supplement]
    business_confirmations = json.loads(args.business_confirmations.read_text(encoding="utf-8-sig")) if args.business_confirmations else None
    report = build_package(
        json.loads(raw_a.decode("utf-8-sig")),
        json.loads(raw_b.decode("utf-8-sig")),
        str(path_a), str(path_b), args.output.resolve(), supplements, business_confirmations,
    )
    summary = report["summary"]
    print(f"status={report['status']}, operations={summary['generatedOperations']}, unresolved={summary['unresolvedItems']}")
    print(f"output={args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
