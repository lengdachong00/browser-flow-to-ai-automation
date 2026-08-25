import ast
import json
import unittest
from pathlib import Path

from build_workflow_from_recordings import _config_template, _coverage_audit, _locator_quality, build_package


class WorkflowBuildTests(unittest.TestCase):
    def test_coverage_audit_never_silently_drops_effective_sequence(self):
        recordings = {"steps": [{"sequence": 1, "action": "click"}, {"sequence": 2, "action": "input"}]}
        ir = {"operations": [{"recordingSequences": {"A": 1, "B": 1}}], "unresolved": []}
        cross = {"matchedSteps": [], "ignoredUnmatchedSteps": [{"recording": "A", "sequence": 2}], "unmatchedSteps": [{"recording": "B", "sequence": 2}]}
        audit = _coverage_audit(recordings, recordings, ir, cross)
        self.assertEqual(audit["A"]["uncovered"], [])
        self.assertEqual(audit["B"]["uncovered"], [])
        self.assertEqual(audit["A"]["ignoredWithEvidence"], [2])
        self.assertEqual(audit["B"]["reviewRequired"], [2])

    def test_coverage_audit_accepts_paired_ignored_noise(self):
        left = {"steps": [{"sequence": 3, "action": "click"}]}
        right = {"steps": [{"sequence": 8, "action": "click"}]}
        cross = {"matchedSteps": [], "unmatchedSteps": [], "ignoredUnmatchedSteps": [{
            "recording": "A+B", "sequence": {"A": 3, "B": 8}, "classification": "paired-input-focus-noise",
        }]}
        audit = _coverage_audit(left, right, {"operations": [], "unresolved": []}, cross)
        self.assertEqual(audit["A"]["ignoredWithEvidence"], [3])
        self.assertEqual(audit["B"]["ignoredWithEvidence"], [8])
        self.assertEqual(audit["A"]["uncovered"], [])
        self.assertEqual(audit["B"]["uncovered"], [])

    def test_locator_quality_flags_long_exact_and_dynamic_count(self):
        ir = {"operations": [{"id": "x", "target": {"role": "group", "name": "A" * 120, "exact": True}}, {"id": "y", "target": {"role": "group", "name": "Items (3", "exact": True}}]}
        findings = _locator_quality(ir)
        self.assertEqual({item["operationId"] for item in findings}, {"x", "y"})

    def test_config_template_keeps_web_text_out_of_generated_code(self):
        ir = {"operations": [
            {"operation": "fill-from-config", "configKey": "input_1"},
            {"operation": "set-exact-collection", "configKey": "collection_1", "observedTargetValues": ["Alpha"]},
        ]}
        self.assertEqual(_config_template(ir), {"input_1": "", "collection_1": ["Alpha"]})

    def test_build_package_writes_auditable_candidate(self):
        def capture(sequence: int, value: str) -> dict:
            return {
                "format": "business-web-flow-capture", "version": 4,
                "steps": [{
                    "sequence": sequence, "action": "input", "url": "http://example.test/form",
                    "element": {"role": "textbox", "name": "Title"},
                    "details": {"value": value},
                }],
            }

        output = Path.cwd() / "work" / "test-build-output"
        report = build_package(capture(1, "first"), capture(2, "second"), "a.json", "b.json", output)
        self.assertEqual(report["status"], "not-runtime-ready")
        self.assertEqual(report["summary"]["generatedOperations"], 1)
        self.assertTrue((output / "build-report.json").exists())
        self.assertTrue((output / "flow.py").exists())
        self.assertTrue((output / "traceability.json").exists())
        self.assertEqual(json.loads((output / "config.json").read_text(encoding="utf-8")), {"input_1": ""})
        ast.parse((output / "generated-flow.py").read_text(encoding="utf-8"))
