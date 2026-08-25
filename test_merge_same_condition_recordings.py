from __future__ import annotations

import unittest

from merge_same_condition_recordings import merge_recordings, semantic_text


def step(sequence, *, name, locator, action="click", intent="移除联系人", transitions=None):
    return {
        "id": f"s{sequence}", "order": sequence, "sequence": sequence,
        "action": action, "intent": intent,
        "element": {"role": "menuitem", "name": name},
        "locatorEvidence": {
            "accepted": [{"kind": "role", "value": locator}],
            "scopedStrategies": [],
        },
        "controlTransitions": transitions or [],
    }


def capture(steps):
    return {"format": "business-web-flow-capture", "version": 4, "steps": steps}


class SameConditionMergeTests(unittest.TestCase):
    def test_icon_words_do_not_become_business_identity(self):
        self.assertEqual(semantic_text('delete 移除“联系人”目标'), '移除“联系人”目标')
        self.assertEqual(semantic_text('\u200b'), '')

    def test_aligns_same_step_and_keeps_only_cross_recording_locator(self):
        a = capture([step(1, name='delete 移除“联系人”目标', locator='role=menuitem; name="移除联系人"')])
        b = capture([step(3, name='移除“联系人”目标', locator='role=menuitem; name="移除联系人"')])
        result = merge_recordings(a, b)
        self.assertEqual(result["summary"], {
            "matchedSteps": 1, "unmatchedSteps": 0,
            "ignoredNoiseSteps": 0,
            "stepsWithCrossRecordingLocator": 1, "supplementalRecordings": 0,
            "unmatchedResolvedBySupplement": 0, "locatorsResolvedBySupplement": 0, "readyForGeneration": True,
        })
        item = result["matchedSteps"][0]
        self.assertEqual(item["evidenceStepId"], "XR-A1-B3")
        self.assertTrue(item["stableEvidence"]["acceptedLocators"][0]["evidenceId"].startswith("XR-A1-B3-L"))
        self.assertEqual(item["recordingSequences"], {"A": 1, "B": 3})
        self.assertEqual(item["differences"][0]["kind"], "accessible-name-changed")
        self.assertTrue(item["generationGuidance"]["doesNotEstablishBusinessRule"])

    def test_unmatched_step_is_not_silently_discarded(self):
        a = capture([step(1, name="潜在客户", locator="role=tab; name=潜在客户", intent="选择潜在客户")])
        b = capture([step(1, name="搜索", locator="role=tab; name=搜索", intent="选择搜索")])
        result = merge_recordings(a, b)
        self.assertEqual(result["summary"]["matchedSteps"], 0)
        self.assertEqual(result["summary"]["unmatchedSteps"], 2)
        self.assertFalse(result["summary"]["readyForGeneration"])

    def test_transition_mismatch_remains_visible(self):
        transition = {"kind": "conditional-field-appeared", "control": {"role": "textbox", "name": "网站"}}
        a = capture([step(1, name="网站访问次数", locator="role=checkbox; name=网站访问次数", intent="启用网站", transitions=[transition])])
        b = capture([step(1, name="网站访问次数", locator="role=checkbox; name=网站访问次数", intent="启用网站")])
        result = merge_recordings(a, b)
        differences = result["matchedSteps"][0]["differences"]
        self.assertTrue(any(item["kind"] == "transition-difference" for item in differences))

    def test_unmatched_input_wrapper_is_ignored_only_with_negative_change_evidence(self):
        wrapper = {
            "sequence": 1, "action": "click", "element": {"role": None, "name": "", "tag": "material-input"},
            "controlTransitions": [], "selectedCollectionEvidence": {"changed": False},
        }
        result = merge_recordings(capture([wrapper]), capture([step(2, name="Continue", locator="role=button; name=Continue", intent="Continue")]))
        self.assertEqual(result["summary"]["ignoredNoiseSteps"], 1)
        self.assertEqual(result["ignoredUnmatchedSteps"][0]["classification"], "focus-noise")
        self.assertEqual(result["ignoredUnmatchedSteps"][0]["disposition"], "ignored-with-evidence")

    def test_unmatched_semantic_action_remains_review_required(self):
        a = capture([step(1, name="Delete account", locator="role=button; name=Delete account", intent="Delete account")])
        b = capture([step(1, name="Continue", locator="role=button; name=Continue", intent="Continue")])
        result = merge_recordings(a, b)
        self.assertTrue(all(item["classification"] == "review-required" for item in result["unmatchedSteps"]))

    def test_targeted_supplement_can_resolve_one_sided_omission(self):
        language = step(2, name="check_box_outline_blank 简体中文", locator="role=option; name=简体中文", intent="选择简体中文")
        a = capture([language])
        b = capture([step(1, name="下一步", locator="role=button; name=下一步", intent="前进")])
        supplement = capture([step(9, name="简体中文", locator="role=option; name=简体中文", intent="选择简体中文")])
        result = merge_recordings(a, b, supplements=[("targeted", supplement)])
        self.assertEqual(result["summary"]["unmatchedResolvedBySupplement"], 1)
        self.assertEqual(result["summary"]["unmatchedSteps"], 1)
        self.assertEqual(result["supplementalMatches"][0]["classification"], "supported-by-two-recordings")
        self.assertTrue(result["supplementalMatches"][0].get("promotedToMatchedEvidence"))

    def test_one_supplement_step_cannot_prove_two_unmatched_actions(self):
        duplicate_a = step(1, name="设置创意", locator="role=button; name=设置创意", intent="设置创意")
        duplicate_b = step(2, name="设置创意", locator="role=button; name=设置创意", intent="设置创意")
        peer = step(9, name="继续", locator="role=button; name=继续", intent="继续")
        replay = step(7, name="设置创意", locator="role=button; name=设置创意", intent="设置创意")
        result = merge_recordings(
            capture([duplicate_a, duplicate_b]), capture([peer]),
            supplements=[("targeted", capture([replay]))],
        )
        self.assertEqual(result["summary"]["unmatchedResolvedBySupplement"], 1)
        self.assertEqual(result["summary"]["unmatchedSteps"], 2)
        used = [(item["supplement"], item["supplementSequence"]) for item in result["supplementalMatches"]]
        self.assertEqual(len(used), len(set(used)))

    def test_click_immediately_before_text_input_is_focus_noise_with_negative_evidence(self):
        focus = {
            "sequence": 1, "action": "click", "element": {"role": "textbox", "name": "输入简短标题", "tag": "textarea"},
            "controlTransitions": [], "selectedCollectionEvidence": {"changed": False},
        }
        text_input = {
            "sequence": 2, "action": "input", "element": {"role": "textbox", "name": "标题", "tag": "textarea"},
            "controlTransitions": [], "selectedCollectionEvidence": {"changed": False},
        }
        peer = step(9, name="继续", locator="role=button; name=继续", intent="继续")
        result = merge_recordings(capture([focus, text_input]), capture([peer]))
        ignored = result["ignoredUnmatchedSteps"]
        self.assertEqual(len(ignored), 1)
        self.assertEqual(ignored[0]["classification"], "input-focus-noise")

    def test_label_then_textbox_click_then_input_collapses_to_input(self):
        label = {
            "sequence": 1, "action": "click",
            "element": {"role": None, "name": "输入简短标题", "tag": "div", "context": {"row": {"anchor": "输入简短标题"}}},
            "controlTransitions": [{"kind": "conditional-field-disappeared", "control": {"role": "textbox", "name": "old"}}],
            "selectedCollectionEvidence": {"changed": False},
        }
        focus = {
            "sequence": 2, "action": "click",
            "element": {"role": "textbox", "name": "", "tag": "textarea", "context": {"row": {"anchor": "输入简短标题"}}},
        }
        entry = {"sequence": 3, "action": "input", "element": {"role": "textbox", "name": "new", "tag": "textarea"}}
        peer = step(9, name="继续", locator="role=button; name=继续", intent="继续")
        result = merge_recordings(capture([label, focus, entry]), capture([peer]))
        ignored = result["ignoredUnmatchedSteps"]
        self.assertTrue(any(item["classification"] == "input-label-focus-noise" for item in ignored))

    def test_targeted_semantic_replay_can_reject_preceding_wrapper_click(self):
        url = "https://example.test/flow?currentStep=settings"
        wrapper = step(1, name="返回 下一步", locator="css=.footer", intent="点击容器")
        wrapper["element"].update({"role": None, "tag": "div"})
        wrapper["url"] = url
        wrapper["selectedCollectionEvidence"] = {"before": [{"value": "A"}], "after": [], "changed": True}
        wrapper["observation"] = {"before": {"dialogDepth": 1}, "after": {"dialogDepth": 1}, "mutations": []}
        semantic = step(2, name="下一步", locator='role=button; name="下一步"', intent="点击下一步")
        semantic["element"].update({"role": "button", "tag": "button"})
        semantic["url"] = url
        semantic["observation"] = {
            "before": {"dialogDepth": 1, "component": {"overlayOpen": False}},
            "after": {"dialogDepth": 1, "component": {"overlayOpen": False}},
            "mutations": [{"type": "childList"}],
        }
        peer = {**semantic, "sequence": 8, "id": "s8"}
        replay = {**semantic, "sequence": 1, "id": "replay"}
        result = merge_recordings(capture([wrapper, semantic]), capture([peer]), supplements=[("targeted", capture([replay]))])
        ignored = result["ignoredUnmatchedSteps"]
        self.assertEqual(len(ignored), 1)
        self.assertEqual(ignored[0]["classification"], "redundant-container-click-supported-by-targeted-replay")

    def test_targeted_recording_can_prove_nested_semantic_leaf(self):
        base_a = step(1, name="Clicks", locator="css=deep", intent="Select Clicks")
        base_b = step(1, name="Clicks", locator="css=deep", intent="Select Clicks")
        base_a["element"].update({"role": "", "tag": "div"}); base_b["element"].update({"role": "", "tag": "div"})
        base_a["locatorEvidence"]["accepted"] = []; base_b["locatorEvidence"]["accepted"] = []
        supplement = step(9, name="Clicks", locator="unused", intent="Select Clicks")
        supplement["element"].update({"role": "option", "tag": "span"})
        supplement["locatorEvidence"] = {
            "accepted": [], "scopedStrategies": [],
            "evaluated": [{"type": "semantic", "matchCount": 3, "matchedRecordedTarget": True}],
            "localStructure": {"targetAndAncestors": [
                {"depth": 0, "role": "option", "accessibleName": "Clicks"},
                {"depth": 1, "role": "option", "accessibleName": "Clicks"},
                {"depth": 2, "role": "option", "accessibleName": "Clicks"},
            ]},
        }
        result = merge_recordings(capture([base_a]), capture([base_b]), supplements=[("targeted", capture([supplement]))])
        locator = result["matchedSteps"][0]["stableEvidence"]["acceptedLocators"][0]
        self.assertEqual(locator["type"], "semantic-leaf")
        self.assertEqual(result["summary"]["locatorsResolvedBySupplement"], 1)

    def test_two_supplements_can_replace_generic_click_with_same_semantic_outcome(self):
        generic = {
            "sequence": 5, "action": "click", "url": "https://example.test/edit",
            "element": {"role": None, "name": "", "tag": "div"}, "locatorEvidence": {"accepted": []},
            "observation": {"before": {"dialogDepth": 0}, "after": {"dialogDepth": 1}, "mutations": [{"type": "childList"}]},
        }
        unrelated = step(9, name="继续", locator="role=button; name=继续", intent="继续")
        semantic_a = step(2, name="设置创意", locator="role=button; name=设置创意", intent="设置创意")
        semantic_b = step(7, name="设置创意", locator="role=button; name=设置创意", intent="设置创意")
        for candidate, mutations in ((semantic_a, [{"type": "childList"}, {"type": "attribute"}]), (semantic_b, [{"type": "attribute"}, {"type": "childList"}, {"type": "childList"}])):
            candidate["url"] = "https://example.test/edit"
            candidate["observation"] = {"before": {"dialogDepth": 0}, "after": {"dialogDepth": 1}, "mutations": mutations}
        generic["observation"]["mutations"].append({"type": "attribute"})
        result = merge_recordings(
            capture([generic]), capture([unrelated]),
            supplements=[("one", capture([semantic_a])), ("two", capture([semantic_b]))],
        )
        self.assertEqual(result["summary"]["unmatchedSteps"], 1)
        self.assertEqual(len(result["semanticReplacementMatches"]), 1)
        replacement = next(item for item in result["matchedSteps"] if item["evidenceStepId"] == "XR-A5-SUP")
        self.assertEqual(replacement["identity"]["name"], "设置创意")
        self.assertTrue(replacement["stableEvidence"]["uniqueLocatorVerifiedTwice"])

    def test_paired_unnamed_textbox_focus_clicks_are_ignored_before_input(self):
        def flow(offset):
            focus = {"sequence": offset, "action": "click", "element": {"role": "textbox", "name": "", "tag": "textarea"}, "controlTransitions": []}
            entry = {"sequence": offset + 1, "action": "input", "element": {"role": "textbox", "name": "copy", "tag": "textarea"}}
            return [focus, entry]
        result = merge_recordings(capture(flow(1)), capture(flow(10)))
        self.assertEqual(result["summary"]["ignoredNoiseSteps"], 2)
        self.assertTrue(all(item["classification"] == "input-focus-noise" for item in result["ignoredUnmatchedSteps"]))

    def test_paired_collection_mechanism_does_not_require_standalone_locator(self):
        left = step(1, name="移除", locator="unused", intent="移除集合成员")
        right = step(2, name="移除", locator="unused", intent="移除集合成员")
        for item in (left, right):
            item["locatorEvidence"]["accepted"] = []
            item["selectedCollectionEvidence"] = {"changed": True, "before": [{"value": "A"}], "after": []}
        result = merge_recordings(capture([left]), capture([right]))
        self.assertTrue(result["matchedSteps"][0]["stableEvidence"]["collectionMechanismVerifiedTwice"])
        self.assertTrue(result["summary"]["readyForGeneration"])

    def test_open_then_close_same_combobox_is_cancelled_exploration(self):
        def toggle(seq, before, after):
            item = step(seq, name="Audience", locator="role=combobox; name=Audience", intent="Audience")
            item["element"]["role"] = "combobox"
            item["url"] = "https://example.test/edit"
            item["controlTransitions"] = [{"kind": "state-changed", "before": {"expanded": before}, "after": {"expanded": after}}]
            return item
        result = merge_recordings(capture([toggle(1, "false", "true"), toggle(2, "true", "false")]), capture([step(9, name="Continue", locator="role=button; name=Continue", intent="Continue")]))
        self.assertEqual(result["summary"]["ignoredNoiseSteps"], 2)
        self.assertTrue(all(item["classification"] == "cancelled-toggle-exploration" for item in result["ignoredUnmatchedSteps"]))

    def test_early_textbox_focus_click_is_ignored_when_same_control_is_filled_later(self):
        focus = step(1, name="Website", locator="role=textbox; name=Website", intent="Website")
        focus["element"]["role"] = "textbox"; focus["url"] = "https://example.test/edit"; focus["controlTransitions"] = []
        other = step(2, name="Mode", locator="role=option; name=Mode", intent="Mode"); other["url"] = focus["url"]
        entry = {"sequence": 4, "action": "input", "url": focus["url"], "element": {"role": "textbox", "name": "Website"}}
        result = merge_recordings(capture([focus, other, entry]), capture([step(9, name="Continue", locator="role=button; name=Continue", intent="Continue")]))
        ignored = result["ignoredUnmatchedSteps"]
        self.assertTrue(any(item["classification"] == "deferred-input-focus-noise" for item in ignored))

    def test_terminal_dialog_close_requires_last_action_in_both_recordings(self):
        def action(seq, name, delta):
            item = step(seq, name=name, locator=f'role=button; name={name}', intent=name)
            item["url"] = "https://example.test/edit"
            item["element"]["context"] = {"scope": [{"role": "dialog", "name": "Creative settings Content"}]}
            item["observation"] = {"before": {"dialogDepth": 1}, "after": {"dialogDepth": 1 + delta}, "mutations": [{"type": "childList"}]}
            return item
        base = capture([action(1, "Middle", -1), action(2, "Done", -1)])
        peer = capture([step(9, name="Other", locator="role=button; name=Other", intent="Other")])
        supplement = capture([action(5, "Middle", -1), action(6, "Done", -1)])
        result = merge_recordings(base, peer, supplements=[("targeted", supplement)])
        terminal = [item for item in result["matchedSteps"] if (item.get("stableEvidence") or {}).get("terminalDialogClosed")]
        self.assertEqual(len(terminal), 1)
        self.assertEqual(terminal[0]["identity"]["name"], "Done")

    def test_generic_supplement_click_cannot_match_a_different_business_row(self):
        def generic(seq, anchor):
            return {
                "sequence": seq, "action": "click", "intent": "点击div",
                "element": {"role": None, "name": "", "tag": "div", "context": {"row": {"anchor": anchor}}},
            }
        result = merge_recordings(
            capture([generic(1, "Website")]),
            capture([step(9, name="Continue", locator="role=button; name=Continue", intent="Continue")]),
            supplements=[("targeted", capture([generic(4, "Template")]))],
        )
        self.assertEqual(result["summary"]["unmatchedResolvedBySupplement"], 0)
        self.assertEqual(result["summary"]["unmatchedSteps"], 2)

    def test_progressbar_click_and_abandoned_terminal_focus_are_ignored(self):
        progress = {"sequence": 1, "action": "click", "element": {"role": "progressbar", "name": "", "tag": "div"}}
        abandoned = {"sequence": 2, "action": "click", "element": {"role": "textbox", "name": "", "tag": "textarea"}}
        peer = step(9, name="Done", locator="role=button; name=Done", intent="Done")
        result = merge_recordings(capture([progress, abandoned]), capture([peer]))
        classes = {item["classification"] for item in result["ignoredUnmatchedSteps"]}
        self.assertEqual(classes, {"non-interactive-progress-click", "abandoned-terminal-input-focus"})

    def test_generic_row_click_is_covered_by_later_named_input(self):
        wrapper = {
            "sequence": 1, "action": "click", "url": "https://example.test/edit",
            "element": {"role": None, "name": "", "tag": "div", "context": {"row": {"anchor": "Website"}}},
        }
        entry = {"sequence": 3, "action": "input", "url": wrapper["url"], "element": {"role": "textbox", "name": "Website"}}
        peer = step(9, name="Done", locator="role=button; name=Done", intent="Done")
        result = merge_recordings(capture([wrapper, entry]), capture([peer]))
        self.assertTrue(any(item["classification"] == "deferred-input-container-focus" for item in result["ignoredUnmatchedSteps"]))

    def test_two_recordings_can_prove_exact_semantic_duplicates_are_equivalent(self):
        def duplicate(seq):
            item = step(seq, name="asset.png", locator="unused", intent="Select asset")
            item["element"]["role"] = "button"
            item["locatorEvidence"] = {
                "accepted": [], "scopedStrategies": [],
                "evaluated": [{"type": "semantic", "matchCount": 2, "matchedRecordedTarget": True}],
                "localStructure": {"visibleSiblings": [{"role": "button", "accessibleName": "asset.png"}]},
            }
            return item
        result = merge_recordings(
            capture([duplicate(1)]), capture([step(9, name="Done", locator="role=button; name=Done", intent="Done")]),
            supplements=[("targeted", capture([duplicate(4)]))],
        )
        promoted = result["supplementalMatches"][0]["promotedToMatchedEvidence"]
        matched = next(item for item in result["matchedSteps"] if item["evidenceStepId"] == promoted)
        self.assertTrue(matched["stableEvidence"]["equivalentSemanticSetVerifiedTwice"])


if __name__ == "__main__":
    unittest.main()
