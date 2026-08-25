from __future__ import annotations

import unittest
from pathlib import Path

from locator_evidence_analyzer import extract_actual_locators, missing_scope_matches


class LocatorEvidenceAnalyzerTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent / "validator-fixtures" / "valid"

    def test_extracts_wrapper_call_and_detects_dropped_row_scope(self):
        source = self.ROOT / "components" / "scope_sample.py"
        source.write_text(
            'async def click_role(page, role, name, scope=None):\n'
            '    owner = scope or page\n'
            '    await owner.get_by_role(role, name=name, exact=True).click()\n\n'
            'async def run(page):\n'
            '    await click_role(page, "button", "Include")\n',
            encoding="utf-8",
        )
        self.addCleanup(lambda: source.unlink(missing_ok=True))
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1",
            "stableEvidence": {"acceptedLocators": [{
                "evidenceId": "XR-A1-B1-L01",
                "scope": {"role": "row", "businessAnchor": "Malaysia"},
                "target": {"role": "button", "businessName": "Include"},
            }]},
        }]}
        actual = extract_actual_locators(self.ROOT)
        failures = missing_scope_matches(actual, cross)
        self.assertTrue(any(item[0].target and item[0].target.name == "Include" for item in failures))

    def test_preserves_explicit_row_scope(self):
        source = self.ROOT / "components" / "scope_sample.py"
        source.write_text(
            'async def run(page):\n'
            '    row = page.get_by_role("row").filter(has_text="Malaysia")\n'
            '    await row.get_by_role("button", name="Include", exact=True).click()\n',
            encoding="utf-8",
        )
        self.addCleanup(lambda: source.unlink(missing_ok=True))
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1",
            "stableEvidence": {"acceptedLocators": [{
                "evidenceId": "XR-A1-B1-L01",
                "scope": {"role": "row", "businessAnchor": "Malaysia"},
                "target": {"role": "button", "businessName": "Include"},
            }]},
        }]}
        self.assertFalse(missing_scope_matches(extract_actual_locators(self.ROOT), cross))

    def test_does_not_require_scope_when_target_is_independently_unique(self):
        source = self.ROOT / "components" / "scope_sample.py"
        source.write_text(
            'async def run(page):\n'
            '    await page.get_by_role("tab", name="New campaign", exact=True).click()\n',
            encoding="utf-8",
        )
        self.addCleanup(lambda: source.unlink(missing_ok=True))
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1",
            "stableEvidence": {"acceptedLocators": [
                {"evidenceId": "scoped", "scope": {"role": "dialog", "name": "changing summary"}, "target": {"role": "tab", "name": "New campaign"}},
                {"evidenceId": "semantic", "type": "semantic", "value": 'role=tab; name="New campaign"', "verifiedAtRecording": True, "matchCount": 1, "matchedRecordedTarget": True},
            ]},
        }]}
        self.assertFalse(missing_scope_matches(extract_actual_locators(self.ROOT), cross))

    def test_preserves_scope_through_locator_guard_helper(self):
        source = self.ROOT / "components" / "scope_sample.py"
        source.write_text(
            'async def one(locator, description):\n    return locator\n\n'
            'async def run(page):\n'
            '    scope = await one(page.get_by_role("fieldset", name="Locations"), "scope")\n'
            '    await scope.get_by_role("combobox", name="Search").fill("x")\n',
            encoding="utf-8",
        )
        self.addCleanup(lambda: source.unlink(missing_ok=True))
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1", "recordingSequences": {"A": 1, "B": 1},
            "stableEvidence": {"acceptedLocators": [{
                "evidenceId": "XR-A1-B1-L01",
                "scope": {"role": "fieldset", "name": "Locations"},
                "target": {"role": "combobox", "businessName": "Search"},
            }]},
        }]}
        self.assertFalse(missing_scope_matches(extract_actual_locators(self.ROOT), cross))


if __name__ == "__main__":
    unittest.main()
