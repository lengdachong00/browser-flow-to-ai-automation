from __future__ import annotations

import unittest

from derive_workflow_ir import _aligned_operation_order, _collection_item_value, derive_ir


def input_step(seq, name, control):
    return {"sequence": seq, "action": "input", "element": {"role": "textbox", "name": name, "context": {"scope": [{"role": "fieldset", "name": "Details"}]}}, "observation": {"before": {"component": {"controls": [control]}}}}


class DeriveWorkflowIRTests(unittest.TestCase):
    def test_b_only_operation_is_projected_between_paired_timeline_anchors(self):
        matched = [
            {"recordingSequences": {"A": 57, "B": 51}},
            {"recordingSequences": {"A": 58, "B": 53}},
        ]
        self.assertEqual(_aligned_operation_order({"A": None, "B": 52}, matched, 0), 57.5)

    def test_check_action_compiles_to_ensure_checked(self):
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1", "recordingSequences": {"A": 1, "B": 1},
            "identity": {"action": "check", "role": "radio", "name": "Sales"},
            "stableEvidence": {"acceptedLocators": [{
                "type": "semantic", "value": 'role=radio; name="Sales"', "verifiedAtRecording": True,
                "matchCount": 1, "matchedRecordedTarget": True, "evidenceId": "XR-A1-B1-L1",
            }]},
        }]}
        result = derive_ir({"steps": []}, {"steps": []}, cross)
        control = next(item for item in result["operations"] if item["operation"] == "ensure-control-state")
        self.assertEqual(control["desiredState"], "checked")
        self.assertEqual(control["target"]["name"], "Sales")

    def test_unpromoted_supplement_becomes_explicit_runtime_variant_unknown(self):
        cross = {"matchedSteps": [], "supplementalMatches": [{
            "baseRecording": "B", "baseSequence": 7, "supplement": "extra.json", "supplementSequence": 4,
            "alignmentScore": 1.0, "identity": {"action": "click", "role": "button", "name": "Asset"},
            "classification": "supported-by-two-recordings",
        }]}
        result = derive_ir({"steps": []}, {"steps": []}, cross)
        finding = next(item for item in result["unresolved"] if "runtime-variant-unknown" in item.get("reason", ""))
        self.assertEqual(finding["recordingSequences"], {"B": [7]})
    def test_collection_value_falls_back_to_item_name_when_recorder_value_is_format_character(self):
        item = {
            "value": "\u200b",
            "item": {"role": "li", "name": "马来西亚 打开下拉菜单 \u200b 移除 \u200b"},
            "removeControl": {"role": "button", "name": "移除 \u200b"},
        }
        self.assertEqual(_collection_item_value(item), "马来西亚")

    def test_evolving_confirmations_coalesce_into_one_exact_collection(self):
        scope_a = {"role": "region", "name": "Hong Remove Search locations"}
        scope_b = {"role": "region", "name": "Malaysia Remove Search locations"}
        hong = {"value": "Hong", "item": {"role": "li", "name": "Hong Remove"}, "removeControl": {"role": "button", "name": "Remove"}, "scope": scope_a}
        malaysia = {"value": "Malaysia", "item": {"role": "li", "name": "Malaysia Remove"}, "removeControl": {"role": "button", "name": "Remove"}, "scope": scope_b}

        def recording():
            return {
                "businessConfirmations": [
                    {"topic": "collection-semantics", "target": scope_a["name"], "answer": "replace-exactly", "stepSequences": [1, 2]},
                    {"topic": "collection-semantics", "target": scope_b["name"], "answer": "replace-exactly", "stepSequences": [3, 4]},
                ],
                "steps": [
                    {"sequence": 1, "action": "input", "url": "https://example.test/edit", "element": {"role": "textbox", "name": "Search locations"}, "details": {"value": "Malaysia"}, "selectedCollectionEvidence": {"before": [hong], "after": [hong], "changed": True}},
                    {"sequence": 2, "action": "click", "url": "https://example.test/edit", "element": {"role": "option", "name": "Malaysia"}, "selectedCollectionEvidence": {"before": [], "after": [], "changed": False}},
                    {"sequence": 3, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Remove"}, "selectedCollectionEvidence": {"before": [hong], "after": [malaysia], "changed": True}},
                    {"sequence": 4, "action": "scroll", "url": "https://example.test/edit", "element": {"role": "main", "name": "Done"}, "selectedCollectionEvidence": {"before": [malaysia], "after": [], "changed": True}},
                ],
            }
        result = derive_ir(recording(), recording(), {"matchedSteps": []})
        exact = [item for item in result["operations"] if item["operation"] == "set-exact-collection"]
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0]["observedTargetValues"], ["Malaysia"])

    def test_incremental_input_uses_stable_recorded_row_anchor(self):
        def recording(offset, values):
            steps = [{
                "sequence": offset, "action": "click",
                "element": {"role": "textbox", "name": "", "context": {"row": {"anchor": "Short title"}, "dialogRelativeCenter": {"y": 0.2}}},
            }]
            for index, value in enumerate(values, 1):
                steps.append({
                    "sequence": offset + index, "action": "input", "details": {"value": value},
                    "element": {"role": "textbox", "name": value, "context": {"row": {"anchor": value}, "dialogRelativeCenter": {"y": 0.2}}},
                })
            return {"steps": steps}
        result = derive_ir(recording(1, ["t", "title"]), recording(10, ["title"]), {"matchedSteps": []})
        fills = [item for item in result["operations"] if item["operation"] == "fill-from-config"]
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0]["target"]["by"], "recorded-row-anchor")
        self.assertEqual(fills[0]["target"]["name"], "Short title")
        self.assertNotIn("t", [item.get("target") for item in result["unresolved"]])

    def test_unnamed_inputs_use_stable_placeholder_and_collapse_repeated_events(self):
        def recording(offset):
            return {"steps": [
                {"sequence": offset, "action": "input", "details": {"value": "draft"}, "element": {"role": "combobox", "name": "", "placeholder": "Enter name"}},
                {"sequence": offset + 2, "action": "input", "details": {"value": "draft"}, "element": {"role": "combobox", "name": "", "placeholder": "Enter name"}},
            ]}
        result = derive_ir(recording(1), recording(10), {"matchedSteps": []})
        fills = [item for item in result["operations"] if item["operation"] == "fill-from-config"]
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0]["target"]["by"], "placeholder")
        self.assertEqual(fills[0]["recordingSequences"], {"A": [1, 3], "B": [10, 12]})

    def test_accepts_unscoped_semantic_click_only_when_unique_in_both_recordings(self):
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1", "recordingSequences": {"A": 1, "B": 1},
            "identity": {"action": "click", "role": "button", "name": "Continue"},
            "stableEvidence": {"acceptedLocators": [{
                "type": "semantic", "value": 'role=button; name="Continue"', "verifiedAtRecording": True,
                "matchCount": 1, "matchedRecordedTarget": True, "evidenceId": "XR-A1-B1-L1",
            }]},
        }]}
        result = derive_ir({"steps": []}, {"steps": []}, cross)
        click = next(item for item in result["operations"] if item["operation"] == "click-in-scope")
        self.assertNotIn("scope", click)
        self.assertTrue(click["crossRecordingUniqueness"])
        self.assertEqual(click["target"]["name"], "Continue")

    def test_unique_semantic_target_beats_full_container_summary_scope(self):
        recording = {"steps": []}
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1", "recordingSequences": {"A": 1, "B": 1},
            "identity": {"action": "click", "role": "tab", "name": "New campaign"},
            "stableEvidence": {"acceptedLocators": [
                {"evidenceId": "scoped", "scope": {"role": "dialog", "name": "New campaign Close Goals Sales Cancel Continue changing summary"}, "target": {"role": "tab", "name": "New campaign"}},
                {"evidenceId": "semantic", "type": "semantic", "value": 'role=tab; name="New campaign"', "verifiedAtRecording": True, "matchCount": 1, "matchedRecordedTarget": True},
            ]},
        }]}
        result = derive_ir(recording, recording, cross)
        click = next(item for item in result["operations"] if item["operation"] == "click-in-scope")
        self.assertNotIn("scope", click)
        self.assertEqual(click["target"]["evidenceId"], "semantic")

    def test_repeated_composite_control_name_compiles_as_full_unique_substring(self):
        phrase = "Lead Encourage customers to act"
        raw = f"people {phrase} people {phrase} check_circle"
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1", "recordingSequences": {"A": 1, "B": 1},
            "identity": {"action": "click", "role": "tab", "name": phrase},
            "stableEvidence": {"acceptedLocators": [{
                "type": "semantic", "value": f'role=tab; name="{raw}"', "verifiedAtRecording": True,
                "matchCount": 1, "matchedRecordedTarget": True, "evidenceId": "XR-A1-B1-L1",
            }]},
        }]}
        result = derive_ir({"steps": []}, {"steps": []}, cross)
        target = result["operations"][0]["target"]
        self.assertEqual(target["name"], phrase)
        self.assertFalse(target["exact"])
        self.assertTrue(target["compositeNameMayRepeat"])

    def test_confirmation_boundaries_include_intermediate_add_action(self):
        scope = {"role": "section", "name": "Members"}
        member = {"value": "Alpha", "item": {"role": "listitem", "name": "Alpha"}, "removeControl": {"role": "button", "name": "Remove Alpha"}, "scope": scope}

        def recording():
            return {
                "businessConfirmations": [{"topic": "collection-semantics", "target": "Members", "answer": "replace-exactly", "stepSequences": [1, 3]}],
                "steps": [
                    {"sequence": 1, "action": "input", "url": "https://example.test/edit", "element": {"role": "textbox", "name": "Member"}, "details": {"value": "Alpha"}, "selectedCollectionEvidence": {"after": [member]}},
                    {"sequence": 2, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Add"}},
                    {"sequence": 3, "action": "scroll", "url": "https://example.test/edit", "element": {"role": "main", "name": "Done"}, "selectedCollectionEvidence": {"after": [member]}},
                ],
            }

        result = derive_ir(recording(), recording(), {"matchedSteps": []})
        exact = next(item for item in result["operations"] if item["operation"] == "set-exact-collection")
        self.assertEqual(exact["evidence"]["addControl"]["name"], "Add")

    def test_collection_does_not_absorb_members_from_another_scope(self):
        members = {"value": "Alpha", "item": {"role": "listitem", "name": "Alpha"}, "removeControl": {"role": "button", "name": "Remove Alpha"}, "scope": {"role": "region", "name": "Members"}}
        languages = {"value": "English", "item": {"role": "listitem", "name": "English"}, "removeControl": {"role": "button", "name": "Remove English"}, "scope": {"role": "region", "name": "Languages"}}

        def recording():
            return {
                "businessConfirmations": [{"topic": "collection-semantics", "target": "Members", "answer": "replace-exactly", "stepSequences": [1, 3]}],
                "steps": [
                    {"sequence": 1, "action": "input", "url": "https://example.test/edit", "element": {"role": "textbox", "name": "Member"}, "details": {"value": "Alpha"}, "selectedCollectionEvidence": {"after": [members]}},
                    {"sequence": 2, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Add"}},
                    {"sequence": 3, "action": "scroll", "url": "https://example.test/edit", "element": {"role": "main", "name": "Done"}, "selectedCollectionEvidence": {"after": [members, languages]}},
                ],
            }

        result = derive_ir(recording(), recording(), {"matchedSteps": []})
        exact = next(item for item in result["operations"] if item["operation"] == "set-exact-collection")
        self.assertEqual(exact["observedTargetValues"], ["Alpha"])

    def test_collection_is_recovered_by_scope_when_confirmation_lands_on_passive_step(self):
        member = {"value": "Alpha", "item": {"role": "listitem", "name": "Alpha"}, "removeControl": {"role": "button", "name": "Remove Alpha"}, "scope": {"role": "region", "name": "Members"}}

        def recording(confirmed_sequence):
            return {
                "businessConfirmations": [{"topic": "collection-semantics", "target": "Members", "answer": "replace-exactly", "stepSequences": [confirmed_sequence]}],
                "steps": [
                    {"sequence": 1, "action": "input", "url": "https://example.test/edit", "element": {"role": "textbox", "name": "Member"}, "details": {"value": "Alpha"}},
                    {"sequence": 2, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Add"}},
                    {"sequence": 3, "action": "scroll", "url": "https://example.test/edit", "element": {"role": "main", "name": "Done"}, "selectedCollectionEvidence": {"after": [member]}},
                    {"sequence": 4, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Continue"}},
                ],
            }

        result = derive_ir(recording(4), recording(3), {"matchedSteps": []})
        exact = next(item for item in result["operations"] if item["operation"] == "set-exact-collection")
        self.assertEqual(exact["recordingSequences"], {"A": [1, 2, 3], "B": [1, 2, 3]})

    def test_derives_scoped_click_condition_fill_and_terminal(self):
        control = {"role": "checkbox", "name": "check_box Website access", "checked": "true"}
        a = {"steps": [input_step(2, "Website URL", control), {"sequence": 3, "action": "scroll", "element": {"role": "main", "name": "Review"}}]}
        b = {"steps": [input_step(2, "Website URL", control), {"sequence": 3, "action": "scroll", "element": {"role": "main", "name": "Review"}}]}
        cross = {"matchedSteps": [{"evidenceStepId": "XR-A1-B1", "identity": {"action": "click", "role": "button", "name": "Edit"}, "stableEvidence": {"acceptedLocators": [{"evidenceId": "XR-A1-B1-L01", "scope": {"role": "row", "name": "Customer 42"}, "target": {"role": "button", "name": "Edit"}}]}}]}
        result = derive_ir(a, b, cross)
        kinds = [item["operation"] for item in result["operations"]]
        self.assertIn("click-in-scope", kinds); self.assertIn("ensure-control-state", kinds)
        self.assertIn("fill-from-config", kinds); self.assertIn("verify-stage", kinds)

    def test_unnamed_composite_scope_uses_descendant_seen_in_both_recordings(self):
        def recording(sequence):
            return {"steps": [
                {"sequence": sequence - 1, "action": "click", "element": {"role": "button", "name": "Open"}, "observation": {"mutations": [
                    {"added": [{"role": "menuitem", "accessibleName": "Campaign"}, {"role": "menuitem", "accessibleName": "Ad group"}]}
                ]}},
                {"sequence": sequence, "action": "click", "element": {"role": "menuitem", "name": "Campaign"}},
            ]}
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A2-B4", "recordingSequences": {"A": 2, "B": 4},
            "identity": {"action": "click", "role": "menuitem", "name": "Campaign"},
            "stableEvidence": {"acceptedLocators": [{
                "evidenceId": "XR-A2-B4-L01",
                "scope": {"role": "menu", "name": "Campaign Ad group Assets"},
                "target": {"role": "menuitem", "name": "Campaign"},
            }]},
        }]}
        result = derive_ir(recording(2), recording(4), cross)
        click = next(item for item in result["operations"] if item["operation"] == "click-in-scope")
        self.assertEqual(click["scopeAnchor"], {"role": "menuitem", "name": "Ad group", "exact": True})

    def test_business_row_action_beats_full_concatenated_row_scope(self):
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A1-B1", "recordingSequences": {"A": 1, "B": 1},
            "identity": {"action": "click", "role": "button", "name": "Options"},
            "stableEvidence": {"acceptedLocators": [
                {"evidenceId": "weak", "scope": {"role": "row", "name": "Customer Default 6 actions Options"}, "target": {"role": "button", "name": "Options"}},
                {"evidenceId": "strong", "kind": "business-row-action", "scope": {"role": "row", "name": "Customer Default 6 actions Options", "businessAnchor": "Customer Default"}, "target": {"role": "button", "businessName": "Options"}},
            ]},
        }]}
        result = derive_ir({"steps": []}, {"steps": []}, cross)
        click = result["operations"][0]
        self.assertEqual(click["scope"], {"role": "row", "name": "Customer Default", "exact": False, "evidenceId": "strong", "businessAnchor": True})
        self.assertEqual(click["target"]["name"], "Options")

    def test_labelled_combobox_separates_stable_label_from_current_value(self):
        def recording(sequence):
            return {"steps": [{
                "sequence": sequence, "action": "click",
                "element": {
                    "role": "combobox", "ariaLabelledBy": "label-id value-id",
                    "name": "Choose metric help_outline Conversions arrow_drop_down Conversions arrow_drop_down",
                    "text": "Conversions arrow_drop_down",
                },
            }]}
        cross = {"matchedSteps": [{
            "evidenceStepId": "XR-A2-B4", "recordingSequences": {"A": 2, "B": 4},
            "identity": {"action": "click", "role": "combobox", "name": "Choose metric Conversions Conversions"},
            "stableEvidence": {"acceptedLocators": [{
                "type": "semantic", "value": 'role=combobox; name="Choose metric help_outline Conversions arrow_drop_down Conversions arrow_drop_down"',
                "verifiedAtRecording": True, "matchCount": 1, "matchedRecordedTarget": True, "evidenceId": "stable",
            }]},
        }]}
        result = derive_ir(recording(2), recording(4), cross)
        target = result["operations"][0]["target"]
        self.assertEqual(target, {"role": "combobox", "name": "Choose metric", "exact": False, "formLabelAnchor": True, "evidenceId": "stable"})

    def test_main_landmark_summary_is_not_used_to_scope_input_prerequisite(self):
        control = {"role": "radio", "name": "radio_button_checked Custom location", "checked": "true"}
        def recording():
            return {"steps": [{
                "sequence": 1, "action": "input",
                "element": {"role": "combobox", "name": "Custom location search", "context": {"scope": [{"role": "main", "name": "Settings entire changing page summary"}]}},
                "observation": {"before": {"component": {"controls": [control]}}},
            }]}
        result = derive_ir(recording(), recording(), {"matchedSteps": []})
        ensure = next(item for item in result["operations"] if item["operation"] == "ensure-control-state")
        self.assertNotIn("scope", ensure)
        self.assertTrue(ensure["runtimeUniquenessRequired"])
        self.assertEqual(ensure["target"]["name"], "Custom location")

    def test_collapses_confirmed_collection_steps_into_one_operation(self):
        scope = {"role": "section", "name": "Recipient settings"}
        old = {"value": "old@example.com", "item": {"role": "listitem", "name": "old@example.com"}, "removeControl": {"role": "button", "name": "Remove old@example.com"}, "scope": scope}
        new = {"value": "new@example.com", "item": {"role": "listitem", "name": "new@example.com"}, "removeControl": {"role": "button", "name": "Remove new@example.com"}, "scope": scope}
        recording = {
            "businessConfirmations": [{"topic": "collection-semantics", "target": "Recipient settings", "answer": "replace-exactly", "stepSequences": [1, 2, 3]}],
            "steps": [
                {"sequence": 1, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Remove old@example.com"}, "selectedCollectionEvidence": {"before": [old], "after": [], "changed": True}},
                {"sequence": 2, "action": "input", "url": "https://example.test/edit", "details": {"value": "new@example.com"}, "element": {"role": "textbox", "name": "Add email"}, "selectedCollectionEvidence": {"before": [], "after": [new], "changed": True}},
                {"sequence": 3, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Add recipient"}, "selectedCollectionEvidence": {"before": [], "after": [new], "changed": True}},
            ],
        }
        result = derive_ir(recording, recording, {"matchedSteps": []})
        exact = [item for item in result["operations"] if item["operation"] == "set-exact-collection"]
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0]["target"], {"role": "region", "name": "Recipient settings", "exact": True})
        self.assertEqual(exact[0]["evidence"]["removeControl"]["name"], "Remove {value}")
        self.assertFalse(exact[0]["evidence"]["removeControl"]["exact"])
        self.assertTrue(exact[0]["evidence"]["removeControl"]["operationNameMayAppendValue"])
        self.assertNotIn("fill-from-config", [item["operation"] for item in result["operations"]])

    def test_user_confirmed_control_state_requires_support_from_both_recordings(self):
        def recording(sequence):
            return {"steps": [{
                "sequence": sequence, "action": "scroll", "element": {"role": "main", "name": "Settings"},
                "observation": {"after": {"component": {"controls": [
                    {"role": "checkbox", "name": "check_box_outline_blank Partner network", "checked": "false"}
                ]}}},
            }]}
        confirmation = [{"role": "checkbox", "name": "Partner network", "desiredState": "unchecked"}]
        result = derive_ir(recording(4), recording(7), {"matchedSteps": []}, confirmation)
        operation = next(item for item in result["operations"] if item["id"] == "confirmed-control-1")
        self.assertEqual(operation["desiredState"], "unchecked")
        self.assertEqual(operation["confirmationStatus"], "user-confirmed")
        self.assertEqual(operation["recordingSequences"], {"A": [4], "B": [7]})

    def test_derives_candidate_selection_as_collection_add_mechanism(self):
        scope = {"role": "region", "name": "Assigned roles"}
        old = {"value": "Viewer", "item": {"role": "listitem", "name": "Viewer"}, "removeControl": {"role": "button", "name": "Remove Viewer"}, "scope": scope}
        new = {"value": "Reviewer", "item": {"role": "listitem", "name": "Reviewer"}, "removeControl": {"role": "button", "name": "Remove Reviewer"}, "scope": scope}
        recording = {
            "businessConfirmations": [{"topic": "collection-semantics", "target": "Assigned roles", "answer": "replace-exactly", "stepSequences": [1, 2, 3]}],
            "steps": [
                {"sequence": 1, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Viewer", "ariaLabel": "Remove Viewer"}, "selectedCollectionEvidence": {"before": [old], "after": [], "changed": True}},
                {"sequence": 2, "action": "input", "url": "https://example.test/edit", "details": {"value": "Reviewer"}, "element": {"role": "combobox", "name": "Find role"}, "selectedCollectionEvidence": {"before": [], "after": [], "changed": False}},
                {"sequence": 3, "action": "click", "url": "https://example.test/edit", "element": {"role": "option", "name": "Reviewer"}, "selectedCollectionEvidence": {"before": [], "after": [new], "changed": True}},
            ],
        }
        result = derive_ir(recording, recording, {"matchedSteps": []})
        exact = next(item for item in result["operations"] if item["operation"] == "set-exact-collection")
        self.assertEqual(exact["evidence"]["candidate"]["name"], "{value}")
        self.assertTrue(exact["evidence"]["candidate"]["exact"])
        self.assertNotIn("addControl", exact["evidence"])

    def test_rejects_navigation_lookalike_instead_of_calling_it_a_collection(self):
        scope = {"role": "region", "name": "Search results"}
        old = {"value": "Old", "item": {"role": "listitem", "name": "Old"}, "removeControl": {"role": "button", "name": "Remove Old"}, "scope": scope}
        new = {"value": "New", "item": {"role": "listitem", "name": "New"}, "removeControl": {"role": "button", "name": "Remove New"}, "scope": scope}
        recording = {"businessConfirmations": [{"topic": "collection-semantics", "target": "Search results", "answer": "replace-exactly", "stepSequences": [1, 2, 3]}], "steps": [
            {"sequence": 1, "action": "click", "url": "https://example.test/search", "element": {"role": "button", "name": "Remove Old"}, "selectedCollectionEvidence": {"before": [old], "after": [], "changed": True}},
            {"sequence": 2, "action": "input", "url": "https://example.test/search", "details": {"value": "New"}, "element": {"role": "textbox", "name": "Search"}, "selectedCollectionEvidence": {"before": [], "after": [new], "changed": True}},
            {"sequence": 3, "action": "click", "url": "https://example.test/details/new", "element": {"role": "button", "name": "Open"}, "selectedCollectionEvidence": {"before": [], "after": [new], "changed": True}},
        ]}
        result = derive_ir(recording, recording, {"matchedSteps": []})
        self.assertNotIn("set-exact-collection", [item["operation"] for item in result["operations"]])
        rejected = next(item for item in result["rejectedHypotheses"] if item.get("counterEvidence"))
        self.assertTrue(any("navigation occurred" in reason for reason in rejected["counterEvidence"]))

    def test_derives_candidate_row_action_without_platform_rules(self):
        scope = {"role": "region", "name": "Selected products"}
        old = {"value": "Old product", "item": {"role": "row", "name": "Old product"}, "removeControl": {"role": "button", "name": "Remove Old product"}, "scope": scope}
        new = {"value": "Product 42", "item": {"role": "row", "name": "Product 42"}, "removeControl": {"role": "button", "name": "Remove Product 42"}, "scope": scope}
        recording = {"businessConfirmations": [{"topic": "collection-semantics", "target": "Selected products", "answer": "replace-exactly", "stepSequences": [1, 2, 3]}], "steps": [
            {"sequence": 1, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Remove Old product"}, "selectedCollectionEvidence": {"before": [old], "after": [], "changed": True}},
            {"sequence": 2, "action": "input", "url": "https://example.test/edit", "details": {"value": "Product 42"}, "element": {"role": "combobox", "name": "Find product"}, "selectedCollectionEvidence": {"before": [], "after": [], "changed": False}},
            {"sequence": 3, "action": "click", "url": "https://example.test/edit", "element": {"role": "button", "name": "Add"}, "locatorEvidence": {"scopedStrategies": [{"kind": "business-row-action", "accepted": True, "scope": {"role": "row", "name": "Product 42 In stock Add", "businessAnchor": "Product 42"}, "target": {"role": "button", "businessName": "Add"}}]}, "selectedCollectionEvidence": {"before": [], "after": [new], "changed": True}},
        ]}
        result = derive_ir(recording, recording, {"matchedSteps": []})
        exact = next(item for item in result["operations"] if item["operation"] == "set-exact-collection")
        self.assertEqual(exact["evidence"]["candidateScope"]["name"], "{value}")
        self.assertFalse(exact["evidence"]["candidateScope"]["exact"])
        self.assertEqual(exact["evidence"]["addControlOwner"], "candidate")


if __name__ == "__main__": unittest.main()
