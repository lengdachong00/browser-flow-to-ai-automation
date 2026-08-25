from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent / "chrome-extension"


class CaptureEvidenceContractTests(unittest.TestCase):
    def test_generic_collection_fixture_has_no_ad_platform_dependency(self):
        fixture = (ROOT.parent / "generic-collection-test" / "index.html").read_text(encoding="utf-8")
        for token in ('data-collection="recipients"', 'aria-label="已选邮件收件人"', '移除“${value}”', 'old@example.com'):
            self.assertIn(token, fixture)
        for platform in ("Google Ads", "Facebook Ads", "广告系列"):
            self.assertNotIn(platform, fixture)
        server = (ROOT.parent / "generic-collection-test" / "serve_test_page.py").read_text(encoding="utf-8")
        self.assertIn("ThreadingHTTPServer", server)
        self.assertIn("webbrowser.open", server)

    def test_manifest_and_ui_versions_match(self):
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        popup = (ROOT / "popup.html").read_text(encoding="utf-8")
        self.assertEqual(manifest["version"], "0.41.5")
        self.assertIn("v0.41.5", popup)

    def test_custom_collection_members_require_repetition_and_remove_controls(self):
        source = (ROOT / "content.js").read_text(encoding="utf-8")
        segment = source.split("function collectionItemContainer", 1)[1].split("function safeNodeDescriptor", 1)[0]
        self.assertIn('tag.includes("-")', segment)
        self.assertIn("peers.length >= 2", segment)
        self.assertIn("removablePeers.length >= 2", segment)
        self.assertIn('role: "listitem"', segment)
        self.assertIn('normalizationEvidence:"repeated-custom-members-with-remove-controls"', source)

    def test_export_normalizes_custom_members_from_transition_evidence(self):
        source = (ROOT / "popup.js").read_text(encoding="utf-8")
        segment = source.split("function deriveCollectionEvidence", 1)[1].split("function normalizedExportValue", 1)[0]
        for token in ("mutationBefore", "mutationAfter", "customCandidates", "removalNames", "values.size<2", 'role:"listitem"', "labelled-repeated-custom-members-with-remove-transition"):
            self.assertIn(token, segment)

    def test_schema_exposes_recording_time_locator_evidence(self):
        schema = json.loads((ROOT / "flow-schema-v4.json").read_text(encoding="utf-8"))
        step = schema["properties"]["steps"]["items"]["properties"]
        locator = step["locatorEvidence"]
        self.assertIn("accepted", locator["required"])
        self.assertIn("rejected", locator["required"])
        self.assertIn("scopeChain", locator["required"])
        self.assertIn("localStructure", locator["required"])
        self.assertIn("scopedStrategies", locator["required"])

    def test_content_capture_keeps_verified_counts_and_mutations(self):
        source = (ROOT / "content.js").read_text(encoding="utf-8")
        background = (ROOT / "background.js").read_text(encoding="utf-8")
        for token in (
            "verifiedAtRecording", "matchCount", "matchedRecordedTarget",
            "requiresScope", "structuralScopeChain", "MutationObserver",
            "localStructureSnapshot",
            "conditionalFields", "pendingSelections", "settle:",
        ):
            self.assertIn(token, source)
        self.assertIn("mutations: message.mutations || []", background)
        self.assertIn("stability: message.stability || null", background)

    def test_capture_is_bounded_and_does_not_export_outer_html(self):
        source = (ROOT / "content.js").read_text(encoding="utf-8")
        self.assertIn("changes.length >= 60", source)
        self.assertNotIn("outerHTML", source)

    def test_export_uses_named_json_data_url_and_verifies_result(self):
        source = (ROOT / "popup.js").read_text(encoding="utf-8")
        export_source = (ROOT / "export.js").read_text(encoding="utf-8")
        self.assertIn("pendingJsonExport", source)
        self.assertIn('chrome.runtime.getURL("export.html")', source)
        self.assertIn("showSaveFilePicker", export_source)
        self.assertIn("fileHandle.createWritable()", export_source)
        self.assertNotIn("URL.createObjectURL(new Blob([serialized]", source)

    def test_export_compacts_evidence_and_accepts_scoped_locator(self):
        source = (ROOT / "popup.js").read_text(encoding="utf-8")
        self.assertIn("uniqueMutations.length>=20", source)
        self.assertIn("scopedStrategies?.some(item=>item.accepted)", source)
        self.assertIn("inferredMetadata(state,steps)", source)
        self.assertIn("full evidence is stored in observation.mutations", source)
        self.assertIn('["main","region","heading"].includes(role)', source)

    def test_export_derives_explicit_control_transitions(self):
        source = (ROOT / "popup.js").read_text(encoding="utf-8")
        schema = json.loads((ROOT / "flow-schema-v4.json").read_text(encoding="utf-8"))
        self.assertIn("deriveControlTransitions(step)", source)
        self.assertIn('kind:"conditional-field-appeared"', source)
        self.assertIn("controlTransitions", schema["properties"]["steps"]["items"]["properties"])

    def test_export_derives_selected_collection_evidence(self):
        content = (ROOT / "content.js").read_text(encoding="utf-8")
        popup = (ROOT / "popup.js").read_text(encoding="utf-8")
        schema = json.loads((ROOT / "flow-schema-v4.json").read_text(encoding="utf-8"))
        self.assertIn("selectedCollectionEvidence", content)
        self.assertIn("deriveCollectionEvidence(step)", popup)
        collection_index = popup.index("selectedCollectionEvidence:deriveCollectionEvidence(step)")
        contract_index = popup.index("stateContract:inferStateContract(step)")
        self.assertLess(collection_index, contract_index)
        self.assertIn("selectedCollectionEvidence", schema["properties"]["steps"]["items"]["properties"])
        self.assertIn("businessConfirmations", schema["properties"])
        self.assertIn("collectCollectionConfirmations(steps)", popup)
        self.assertIn("collectionIdentity(step)", popup)
        self.assertIn("stepSequences:[...new Set(group.stepSequences)]", popup)
        self.assertIn('derivedFrom:"collection-semantics=replace-exactly"', popup)
        self.assertIn('source:"user-option-at-export"', popup)
        self.assertIn('?"user-confirmed":"unconfirmed"', popup)
        self.assertIn('(?:所有|全部|all)', content)
        self.assertIn("normalized mutation collection evidence", popup)
        self.assertIn("removalNames", popup)
        self.assertIn('if(!namedValue&&!semanticItem)return null', content)

    def test_collection_ambiguity_is_structural_and_platform_neutral(self):
        popup = (ROOT / "popup.js").read_text(encoding="utf-8")
        segment = popup.split("function businessAmbiguity", 1)[1].split("function inferStateContract", 1)[0]
        self.assertIn("selectedCollectionEvidence", segment)
        self.assertIn("collectionChanged", segment)
        for business_word in ("地域", "地理位置", "语言", "受众", "location", "language", "audience", "goal"):
            self.assertNotIn(business_word, segment)

    def test_capture_builds_semantic_option_and_business_row_strategies(self):
        source = (ROOT / "content.js").read_text(encoding="utf-8")
        for token in (
            "normalizedBusinessName", "semanticScopedStrategies",
            'kind: "collection-option"', 'kind: "business-row-action"',
            "businessAnchor",
            '/(?:^|-)item$/.test(tag)', 'option: \'[role="listbox"] *\'',
        ):
            self.assertIn(token, source)


if __name__ == "__main__":
    unittest.main()
