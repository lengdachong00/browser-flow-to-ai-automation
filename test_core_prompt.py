from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent


class CorePromptTests(unittest.TestCase):
    def test_minimal_generation_contract_is_self_contained_and_short(self):
        text = (ROOT / "AI_CANDIDATE_GENERATION_CONTRACT.md").read_text(encoding="utf-8")
        self.assertLess(len(text), 4000)
        for token in (
            "run_workflow(page, config, control, diagnostics)", "control.checkpoint",
            "diagnostics.evidence", "controlTransitions", "selectedCollectionEvidence",
            "actual==target", "config.schema.json", "traceability.json",
        ):
            self.assertIn(token, text)
        self.assertNotIn("Google Ads", text)
        self.assertNotIn("Facebook Ads", text)

    def test_core_prompt_is_compact_and_platform_neutral(self):
        text = (ROOT / "AI_AUTOMATION_PROMPT_CORE.md").read_text(encoding="utf-8")
        self.assertLess(len(text), 8000)
        self.assertNotIn("Google Ads", text)
        self.assertNotIn("Facebook Ads", text)

    def test_core_prompt_preserves_required_contracts(self):
        text = (ROOT / "AI_AUTOMATION_PROMPT_CORE.md").read_text(encoding="utf-8")
        for token in (
            "locatorEvidence", "controlTransitions", "selectedCollectionEvidence",
            "traceability.json", "validate_candidate_package.py", "严格等于",
            "BUSINESS_WORKFLOW_RUNTIME_API.md",
            "businessRules", "runtime_verified_evidence",
            "known-evidence-missed", "runtime-variant-unknown",
            "cross-recording-workflow-evidence", "unmatchedSteps",
        ):
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()
