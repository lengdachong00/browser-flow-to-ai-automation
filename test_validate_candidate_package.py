from __future__ import annotations

import unittest
import json
from pathlib import Path

from validate_candidate_package import validate


class CandidateEvidenceGateTests(unittest.TestCase):
    FIXTURES = Path(__file__).resolve().parent / "validator-fixtures"

    def test_rejects_count_before_wait_and_unverified_data_attribute(self):
        root = self.FIXTURES / "invalid"
        messages = [item.message for item in validate(root)]
        self.assertTrue(any("before the function's first wait" in message for message in messages))
        self.assertTrue(any("data-*" in message for message in messages))

    def test_locator_adapter_requires_fixture(self):
        root = self.FIXTURES / "invalid"
        self.assertTrue(any("no DOM/locator fixture" in item.message for item in validate(root)))

    def test_locator_fixture_satisfies_gate(self):
        root = self.FIXTURES / "valid"
        self.assertFalse(any("no DOM/locator fixture" in item.message for item in validate(root)))

    def test_wait_before_count_with_later_second_wait_is_valid(self):
        source = self.FIXTURES / "valid" / "components" / "adapter.py"
        text = source.read_text(encoding="utf-8")
        source.write_text(text + '\nasync def ready(item):\n    await item.first.wait_for(state="visible")\n    count = await item.count()\n    if count != 1: raise RuntimeError()\n    await item.wait_for(state="visible")\n', encoding="utf-8")
        self.addCleanup(lambda: source.write_text(text, encoding="utf-8"))
        self.assertFalse(any("first wait" in item.message for item in validate(self.FIXTURES / "valid")))

    def test_traceability_example_has_fixed_contract(self):
        root = Path(__file__).resolve().parent
        example = json.loads((root / "traceability.example.json").read_text(encoding="utf-8"))
        self.assertEqual(example["schemaVersion"], 1)
        self.assertTrue(example["businessRules"])
        item = example["sequenceMap"][0]
        self.assertIn("sequences", item)
        self.assertIn("disposition", item)
        self.assertIn("controlTransitions", example["evidenceConsumption"])
        self.assertIn("selectedCollectionEvidence", example["evidenceConsumption"])

    def test_traceability_requires_business_rules(self):
        root = self.FIXTURES / "valid"
        trace = root / "traceability.json"
        capture = root / "capture.json"
        original = trace.read_text(encoding="utf-8") if trace.exists() else None
        trace.write_text(json.dumps({
            "schemaVersion": 1,
            "sequenceMap": [{"sequences": [1], "disposition": "executed", "function": "run_workflow", "action": "run"}],
            "evidenceConsumption": {
                "controlTransitions": [{"status": "not-applicable"}],
                "selectedCollectionEvidence": [{"status": "not-applicable"}],
            },
        }), encoding="utf-8")
        capture.write_text(json.dumps({"steps": [{"sequence": 1, "action": "click"}]}), encoding="utf-8")
        def restore():
            trace.unlink(missing_ok=True) if original is None else trace.write_text(original, encoding="utf-8")
            capture.unlink(missing_ok=True)
        self.addCleanup(restore)
        self.assertTrue(any("businessRules" in item.message for item in validate(root, capture)))

    def test_traceability_evidence_is_read_from_json_and_must_cover_sequences(self):
        root = self.FIXTURES / "valid"
        trace = root / "traceability.json"
        capture = root / "capture.json"
        original = trace.read_text(encoding="utf-8") if trace.exists() else None
        trace.write_text(json.dumps({
            "schemaVersion": 1,
            "businessRules": [{"id":"r","rule":"r","source":"recording","implementation":["run_workflow"],"tests":["test_run"]}],
            "sequenceMap": [{"sequences":[1],"disposition":"executed","function":"run_workflow","action":"run"}],
            "evidenceConsumption": {
                "controlTransitions": [{"sequences":[1],"status":"consumed"}],
                "selectedCollectionEvidence": [{"sequences":[1],"status":"not-applicable"}],
            },
        }), encoding="utf-8")
        capture.write_text(json.dumps({"steps":[{"sequence":1,"action":"click","controlTransitions":[{}]}]}), encoding="utf-8")
        test_file = root / "tests" / "test_rule.py"
        test_file.write_text("def test_run(): pass\n", encoding="utf-8")
        def restore():
            trace.unlink(missing_ok=True) if original is None else trace.write_text(original, encoding="utf-8")
            capture.unlink(missing_ok=True); test_file.unlink(missing_ok=True)
        self.addCleanup(restore)
        self.assertFalse(any("controlTransitions" in item.message for item in validate(root, capture)))
        data = json.loads(trace.read_text(encoding="utf-8"))
        data["evidenceConsumption"]["controlTransitions"][0]["sequences"] = [2]
        trace.write_text(json.dumps(data), encoding="utf-8")
        self.assertTrue(any("capture sequences: [1]" in item.message for item in validate(root, capture)))

    def test_rejects_literal_typed_business_value(self):
        root = self.FIXTURES / "valid"
        component = root / "components" / "typed.py"
        component.write_text('async def set_value(page, value):\n    await page.fill("literal")\n', encoding="utf-8")
        self.addCleanup(lambda: component.unlink(missing_ok=True))
        self.assertTrue(any("literal is typed" in item.message for item in validate(root)))

    def test_rejects_literal_argument_passed_to_typed_component(self):
        root = self.FIXTURES / "valid"
        component = root / "components" / "typed.py"
        flow = root / "flow.py"
        old_flow = flow.read_text(encoding="utf-8")
        component.write_text('async def set_value(page, value):\n    await page.fill(value)\n', encoding="utf-8")
        flow.write_text(old_flow + '\nasync def typed(page):\n    await set_value(page, "business value")\n', encoding="utf-8")
        self.addCleanup(lambda: component.unlink(missing_ok=True))
        self.addCleanup(lambda: flow.write_text(old_flow, encoding="utf-8"))
        self.assertTrue(any("literal business value" in item.message for item in validate(root)))

    def test_rejects_literal_through_transitive_fill_helper(self):
        root = self.FIXTURES / "valid"
        component = root / "components" / "typed.py"
        flow = root / "flow.py"
        old_flow = flow.read_text(encoding="utf-8")
        component.write_text(
            'async def fill_helper(page, value):\n    await page.fill(value)\n\n'
            'async def ensure_business_value(page, desired):\n    await fill_helper(page, desired)\n',
            encoding="utf-8",
        )
        flow.write_text(old_flow + '\nasync def typed(page):\n    await ensure_business_value(page, "hardcoded")\n', encoding="utf-8")
        self.addCleanup(lambda: component.unlink(missing_ok=True))
        self.addCleanup(lambda: flow.write_text(old_flow, encoding="utf-8"))
        self.assertTrue(any("ensure_business_value" in item.message for item in validate(root)))

    def test_rejects_unsupported_checkpoint_risk(self):
        root = self.FIXTURES / "valid"
        flow = root / "flow.py"
        original = flow.read_text(encoding="utf-8")
        flow.write_text(original + '\nasync def checkpoint(control):\n    await control.checkpoint(risk="create")\n', encoding="utf-8")
        self.addCleanup(lambda: flow.write_text(original, encoding="utf-8"))
        self.assertTrue(any("Unsupported runtime checkpoint risk" in item.message for item in validate(root)))

    def test_cross_recording_business_name_rejects_raw_icon_name(self):
        root = self.FIXTURES / "valid"
        flow = root / "flow.py"
        cross = root / "cross.json"
        original = flow.read_text(encoding="utf-8")
        flow.write_text(original + '\nRAW = "delete Remove contact"\n', encoding="utf-8")
        cross.write_text(json.dumps({"matchedSteps": [{
            "generationGuidance": {"preferCrossRecordingLocators": True},
            "stableEvidence": {"acceptedLocators": [{
                "target": {"businessName": "Remove contact", "rawName": "delete Remove contact"}
            }]},
        }]}), encoding="utf-8")
        self.addCleanup(lambda: flow.write_text(original, encoding="utf-8"))
        self.addCleanup(lambda: cross.unlink(missing_ok=True))
        self.assertTrue(any("icon/decorated raw name" in item.message for item in validate(root, cross_evidence=cross)))

    def test_rejects_incomplete_fixed_collection_reader(self):
        root = self.FIXTURES / "valid"
        component = root / "components" / "collection.py"
        component.write_text(
            'async def read_selected_items(page):\n'
            '    selected = set()\n'
            '    for value in ("expected-a", "expected-b"):\n'
            '        item = page.locator(value)\n'
            '        await item.wait_for(state="visible")\n'
            '        if await item.count(): selected.add(value)\n'
            '    return selected\n', encoding="utf-8",
        )
        self.addCleanup(lambda: component.unlink(missing_ok=True))
        messages = [item.message for item in validate(root)]
        self.assertTrue(any("fixed list of expected values" in message for message in messages))
        self.assertTrue(any("owning collection" in message for message in messages))

    def test_rejects_source_text_behavior_test(self):
        root = self.FIXTURES / "valid"
        test_file = root / "tests" / "test_source_only.py"
        test_file.write_text(
            'from pathlib import Path\n'
            'def test_missing_item_continues():\n'
            '    source = Path("flow.py").read_text()\n'
            '    assert "continue" in source\n', encoding="utf-8",
        )
        self.addCleanup(lambda: test_file.unlink(missing_ok=True))
        self.assertTrue(any("only inspects source text" in item.message for item in validate(root)))

    def test_rejects_terminal_navigation_without_proof(self):
        root = self.FIXTURES / "valid"
        component = root / "components" / "terminal.py"
        component.write_text(
            'async def advance_to_terminal(page):\n    await page.get_by_text("Next").click()\n',
            encoding="utf-8",
        )
        self.addCleanup(lambda: component.unlink(missing_ok=True))
        self.assertTrue(any("without authoritative terminal-state verification" in item.message for item in validate(root)))

    def test_rejects_presence_based_conditional_toggle(self):
        root = self.FIXTURES / "valid"
        component = root / "components" / "toggle.py"
        capture = root / "capture.json"
        component.write_text(
            'async def ensure_option(page):\n'
            '    option = page.get_by_text("Website visits", exact=True)\n'
            '    if await option.count() == 1:\n        await option.click()\n', encoding="utf-8",
        )
        capture.write_text(json.dumps({"steps": [{
            "sequence": 1, "action": "click",
            "observation": {"before": {"component": {"controls": [
                {"role": "checkbox", "name": "check_box_outline_blank Website visits", "checked": "false"}
            ]}}},
        }]}), encoding="utf-8")
        self.addCleanup(lambda: component.unlink(missing_ok=True))
        self.addCleanup(lambda: capture.unlink(missing_ok=True))
        self.assertTrue(any("toggling mechanically" in item.message for item in validate(root, capture)))

    def test_rejects_const_locked_typed_config(self):
        root = self.FIXTURES / "valid"
        component = root / "components" / "typed.py"
        flow = root / "flow.py"
        schema = root / "config.schema.json"
        old_flow = flow.read_text(encoding="utf-8")
        old_schema = schema.read_text(encoding="utf-8") if schema.exists() else None
        component.write_text('async def set_values(page, values):\n    await page.fill(values[0])\n', encoding="utf-8")
        flow.write_text(old_flow + '\nasync def configured(page, config):\n    await set_values(page, config["values"])\n', encoding="utf-8")
        schema.write_text(json.dumps({"properties": {"values": {"const": ["fixed"]}}}), encoding="utf-8")
        self.addCleanup(lambda: component.unlink(missing_ok=True))
        self.addCleanup(lambda: flow.write_text(old_flow, encoding="utf-8"))
        self.addCleanup(lambda: schema.unlink(missing_ok=True) if old_schema is None else schema.write_text(old_schema, encoding="utf-8"))
        self.assertTrue(any("locked by const" in item.message for item in validate(root)))


if __name__ == "__main__":
    unittest.main()
