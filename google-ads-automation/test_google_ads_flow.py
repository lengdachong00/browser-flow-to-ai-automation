import unittest
from pathlib import Path
from unittest.mock import patch

from google_ads_flow import (
    bounded_dataset,
    is_browser_internal_page,
    language_state_satisfied,
    require_human_confirmation,
    validate_config,
    validate_recording_document,
)
from start_browser import port_from_url, profile_directory


class GoogleAdsConfigTests(unittest.TestCase):
    def valid(self):
        return {
            "start_url": "https://ads.google.com/aw/campaigns",
            "campaign_name": "example",
            "business_website": "https://example.com",
            "bidding_focus": "点击次数",
            "location": "马来西亚",
            "language": "英语",
            "connection_mode": "cdp",
            "dry_run": True,
        }

    def test_valid_config(self):
        self.assertEqual(validate_config(self.valid()), [])

    def test_required_fields(self):
        config = self.valid()
        config["campaign_name"] = ""
        self.assertIn("缺少必填配置：campaign_name", validate_config(config))

    def test_rejects_non_google_start_url(self):
        config = self.valid()
        config["start_url"] = "https://example.com"
        self.assertTrue(any("ads.google.com" in item for item in validate_config(config)))

    def test_requires_cdp(self):
        config = self.valid()
        config["connection_mode"] = "persistent"
        self.assertIn("connection_mode 必须为 cdp", validate_config(config))

    def test_only_new_campaign_draft_mode_is_supported(self):
        config = self.valid()
        config["campaign_draft_mode"] = "resume"
        self.assertIn("campaign_draft_mode 当前仅支持 new", validate_config(config))

    def test_browser_internal_pages_are_not_reused(self):
        self.assertTrue(is_browser_internal_page("chrome://intro/"))
        self.assertTrue(is_browser_internal_page("about:blank"))
        self.assertFalse(is_browser_internal_page("https://ads.google.com/aw/campaigns"))

    def test_default_profile_is_isolated_from_project_folder(self):
        with patch.dict("os.environ", {"LOCALAPPDATA": "C:\\AutomationData"}, clear=False):
            profile = profile_directory({})
        self.assertEqual(profile.name, "browser-profile")
        self.assertIn("GoogleAdsAutomation", str(profile))

    def test_configured_profile_directory_is_respected(self):
        configured = Path("C:/AdsProfiles/customer-a")
        self.assertEqual(profile_directory({"profile_dir": str(configured)}), configured.resolve())

    def test_cdp_port_parsing(self):
        self.assertEqual(port_from_url("http://127.0.0.1:9223"), 9223)
        with self.assertRaises(RuntimeError):
            port_from_url("not-a-port")

    def test_language_requires_authoritative_selected_chip_and_closed_picker(self):
        self.assertTrue(language_state_satisfied({"targetSelected": True, "englishSelected": False, "expanded": False}))
        self.assertFalse(language_state_satisfied({"targetSelected": True, "englishSelected": False, "expanded": True}))
        self.assertFalse(language_state_satisfied({"targetSelected": True, "englishSelected": True, "expanded": False}))
        self.assertFalse(language_state_satisfied({"targetSelected": False, "englishSelected": False, "expanded": False}))

    def test_v4_recording_envelope_is_accepted(self):
        capture = {"format": "business-web-flow-capture", "version": 4, "steps": [{"order": 1}]}
        self.assertEqual(validate_recording_document(capture), [])

    def test_invalid_recording_envelope_is_rejected(self):
        errors = validate_recording_document({"format": "unknown", "version": 9, "steps": []})
        self.assertEqual(len(errors), 3)

    def test_already_satisfied_language_state_skips_mutation(self):
        state = {"targetSelected": True, "englishSelected": False, "expanded": False}
        self.assertTrue(language_state_satisfied(state))

    def test_dataset_loop_has_explicit_boundary(self):
        rows = [{"id": 1}, {"id": 2}, {"id": 3}]
        self.assertEqual(bounded_dataset({"dataset": rows, "max_items": 2}), rows[:2])
        with self.assertRaises(ValueError):
            bounded_dataset({"dataset": rows, "max_items": 0})

    def test_dangerous_action_requires_human_confirmation(self):
        with self.assertRaisesRegex(RuntimeError, "人工明确确认"):
            require_human_confirmation("publish")
        require_human_confirmation("publish", confirmed=True)
        require_human_confirmation("reach_keywords_stage")


if __name__ == "__main__":
    unittest.main()
