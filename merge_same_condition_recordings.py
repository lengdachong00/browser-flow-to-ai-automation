"""Merge two same-condition v4 captures into cross-recording evidence."""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from urllib.parse import parse_qs, urlparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ICON_WORDS = {
    "delete", "check", "check_box", "check_box_outline_blank", "radio_button_checked",
    "radio_button_unchecked", "expand_more", "expand_less", "arrow_drop_down", "search",
    "help_outline", "more_vert", "close", "link", "add", "remove", "people",
    "people_outline", "check_circle", "pageview",
}
NOISE_ACTIONS = {"scroll", "business"}


def compact_text(value: Any) -> str:
    text = "".join(char for char in str(value or "") if unicodedata.category(char) != "Cf")
    return re.sub(r"\s+", " ", text).strip()


def semantic_text(value: Any) -> str:
    words = compact_text(value).split()
    words = [word for word in words if word not in ICON_WORDS]
    for size in range(1, len(words) // 2 + 1):
        if words[:size] == words[size:size * 2] and size * 2 == len(words):
            words = words[:size]
            break
    return " ".join(words)


def element_of(step: dict) -> dict:
    element = step.get("element")
    if isinstance(element, dict):
        return element
    target = step.get("target") or step.get("details", {}).get("target")
    return target if isinstance(target, dict) else {}


def step_identity(step: dict) -> dict:
    element = element_of(step)
    contract = step.get("stateContract") or {}
    return {
        "action": compact_text(step.get("action")),
        "intent": semantic_text(contract.get("businessIntent") or step.get("intent")),
        "role": compact_text(element.get("role")),
        "name": semantic_text(element.get("name") or element.get("accessibleName")),
    }


def similarity(left: dict, right: dict) -> float:
    a, b = step_identity(left), step_identity(right)
    score = 0.0
    if a["action"] == b["action"]:
        score += 0.30
    if a["role"] and a["role"] == b["role"]:
        score += 0.20
    if a["intent"] and a["intent"] == b["intent"]:
        score += 0.30
    if a["name"] and b["name"]:
        if a["name"] == b["name"]:
            score += 0.20
        elif a["name"] in b["name"] or b["name"] in a["name"]:
            score += 0.10
    return score


def context_compatible(left: dict, right: dict) -> bool:
    """Weak/generic targets must agree on their recorded business row."""
    left_identity, right_identity = step_identity(left), step_identity(right)
    if left_identity["name"] and right_identity["name"]:
        return True
    left_row = semantic_text((((element_of(left).get("context") or {}).get("row") or {}).get("anchor")))
    right_row = semantic_text((((element_of(right).get("context") or {}).get("row") or {}).get("anchor")))
    return bool(left_row and right_row and left_row == right_row)


@dataclass(frozen=True)
class Pair:
    left: int | None
    right: int | None
    score: float


def align_steps(left: list[dict], right: list[dict], threshold: float = 0.55) -> list[Pair]:
    """Order-preserving weighted alignment; unmatched steps remain explicit."""
    n, m = len(left), len(right)
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    move = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        move[i][0] = "left"
    for j in range(1, m + 1):
        move[0][j] = "right"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            match = similarity(left[i - 1], right[j - 1])
            candidates = [(dp[i - 1][j], "left"), (dp[i][j - 1], "right")]
            if match >= threshold:
                candidates.append((dp[i - 1][j - 1] + match, "match"))
            dp[i][j], move[i][j] = max(candidates, key=lambda item: item[0])
    result: list[Pair] = []
    i, j = n, m
    while i or j:
        direction = move[i][j]
        if direction == "match":
            result.append(Pair(i - 1, j - 1, round(similarity(left[i - 1], right[j - 1]), 3)))
            i -= 1; j -= 1
        elif direction == "left":
            result.append(Pair(i - 1, None, 0.0)); i -= 1
        else:
            result.append(Pair(None, j - 1, 0.0)); j -= 1
    return list(reversed(result))


def locator_signature(item: dict) -> tuple[str, str]:
    kind = compact_text(item.get("kind") or item.get("strategy") or item.get("type"))
    value = compact_text(item.get("value") or item.get("locator"))
    if not value and (item.get("scope") or item.get("target")):
        scope, target = item.get("scope") or {}, item.get("target") or {}
        value = json.dumps({
            "scope": {"role": scope.get("role"), "businessAnchor": scope.get("businessAnchor"), "name": semantic_text(scope.get("name"))},
            "target": {"role": target.get("role"), "businessName": target.get("businessName") or semantic_text(target.get("name") or target.get("rawName"))},
        }, ensure_ascii=False, sort_keys=True)
    return kind, value


def accepted_locators(step: dict) -> dict[tuple[str, str], dict]:
    evidence = step.get("locatorEvidence") or {}
    items = list(evidence.get("accepted") or [])
    items += [item for item in evidence.get("scopedStrategies") or [] if item.get("accepted")]
    return {locator_signature(item): item for item in items if any(locator_signature(item))}


def nested_semantic_leaf(step: dict) -> dict | None:
    identity = step_identity(step)
    if not identity["role"] or not identity["name"]:
        return None
    semantic = next((item for item in ((step.get("locatorEvidence") or {}).get("evaluated") or []) if item.get("type") == "semantic" and item.get("matchedRecordedTarget") and int(item.get("matchCount") or 0) > 1), None)
    if not semantic:
        return None
    chain = ((step.get("locatorEvidence") or {}).get("localStructure") or {}).get("targetAndAncestors") or []
    matching_chain = [item for item in chain if compact_text(item.get("role")) == identity["role"] and semantic_text(item.get("accessibleName") or item.get("text")) == identity["name"]]
    if len(matching_chain) != int(semantic["matchCount"]) or not matching_chain or int(matching_chain[0].get("depth") or 0) != 0:
        return None
    return {
        "type": "semantic-leaf", "role": identity["role"], "name": identity["name"], "leaf": True,
        "accepted": True, "verifiedAtRecording": True, "matchedRecordedTarget": True, "matchCount": 1,
        "proof": {"globalSameNameMatches": semantic["matchCount"], "matchingAncestorChain": len(matching_chain), "targetDepth": 0},
    }


def equivalent_semantic_duplicates(step: dict) -> dict | None:
    identity = step_identity(step)
    if not identity["role"] or not identity["name"]:
        return None
    evaluated = ((step.get("locatorEvidence") or {}).get("evaluated") or [])
    semantic = next((
        item for item in evaluated
        if item.get("type") == "semantic" and item.get("matchedRecordedTarget")
        and int(item.get("matchCount") or 0) > 1
    ), None)
    if not semantic:
        return None
    siblings = ((step.get("locatorEvidence") or {}).get("localStructure") or {}).get("visibleSiblings") or []
    equivalent_siblings = [
        item for item in siblings
        if compact_text(item.get("role")) == identity["role"]
        and semantic_text(item.get("accessibleName") or item.get("text")) == identity["name"]
    ]
    if len(equivalent_siblings) + 1 != int(semantic.get("matchCount") or 0):
        return None
    return {
        "type": "semantic-equivalent-set", "role": identity["role"], "name": identity["name"],
        "accepted": True, "verifiedAtRecording": True, "matchedRecordedTarget": True,
        "matchCount": int(semantic["matchCount"]), "equivalentByExactAccessibleName": True,
    }


def transition_signatures(step: dict) -> set[str]:
    values = set()
    for item in step.get("controlTransitions") or []:
        control = item.get("control") or item.get("after") or item.get("before") or {}
        values.add("|".join((compact_text(item.get("kind")), compact_text(control.get("role")), semantic_text(control.get("name")))))
    return {value for value in values if value.strip("|")}


def page_stage_key(step: dict) -> tuple[str, str]:
    """Compare a page stage without account-, draft-, or session-specific values."""
    parsed = urlparse(compact_text(step.get("url") or step.get("frameUrl")))
    return parsed.path, (parse_qs(parsed.query).get("currentStep") or [""])[0]


def observation_outcome_signature(step: dict) -> tuple:
    observation = step.get("observation") or {}
    before, after = observation.get("before") or {}, observation.get("after") or {}
    before_component, after_component = before.get("component") or {}, after.get("component") or {}
    mutations = observation.get("mutations") or []
    return (
        (after.get("dialogDepth") or 0) - (before.get("dialogDepth") or 0),
        before_component.get("overlayOpen"),
        after_component.get("overlayOpen"),
        tuple(sorted(item.get("type", "") for item in mutations)),
    )


def normalized_observation_outcome(step: dict) -> tuple:
    """Business-level outcome, deliberately ignoring mutation multiplicity."""
    observation = step.get("observation") or {}
    before, after = observation.get("before") or {}, observation.get("after") or {}
    before_component, after_component = before.get("component") or {}, after.get("component") or {}
    return (
        (after.get("dialogDepth") or 0) - (before.get("dialogDepth") or 0),
        before_component.get("overlayOpen"),
        after_component.get("overlayOpen"),
        tuple(sorted({compact_text(item.get("type")) for item in observation.get("mutations") or [] if item.get("type")})),
    )


def common_dialog_anchor(left: dict, right: dict) -> str:
    def dialog_name(step: dict) -> str:
        scopes = ((element_of(step).get("context") or {}).get("scope") or [])
        return semantic_text(next((item.get("name", "") for item in scopes if item.get("role") == "dialog"), ""))
    left_words, right_words = dialog_name(left).split(), dialog_name(right).split()
    shared = []
    for left_word, right_word in zip(left_words, right_words):
        if left_word != right_word: break
        shared.append(left_word)
    return " ".join(shared[:3])


def supplement_replays_semantic_successor(step: dict, source_steps: list[dict], supplement_steps: list[tuple[str, dict]]) -> tuple[str, dict] | None:
    """Prove that a non-semantic wrapper preceding a semantic click is dispensable.

    This is intentionally evidence-heavy: the targeted recording must start at
    the same page stage and reproduce the successor's semantic action and
    observation outcome.  Text resemblance alone is not sufficient.
    """
    identity = step_identity(step)
    sequence = int(step.get("sequence") or 0)
    if identity.get("action") != "click" or identity.get("role") or not identity.get("name"):
        return None
    following = next((candidate for candidate in source_steps if int(candidate.get("sequence") or 0) > sequence), None)
    following_identity = step_identity(following or {})
    if not following or following_identity.get("action") != "click" or not following_identity.get("role"):
        return None
    if not following_identity.get("name") or following_identity["name"] not in identity["name"]:
        return None
    if int(following.get("sequence") or 0) - sequence > 2:
        return None
    expected_stage = page_stage_key(following)
    expected_outcome = observation_outcome_signature(following)
    candidates = [
        (similarity(following, candidate), label, candidate)
        for label, candidate in supplement_steps
        if page_stage_key(candidate) == expected_stage
        and observation_outcome_signature(candidate) == expected_outcome
    ]
    score, label, replay = max(candidates, default=(0.0, "", {}), key=lambda entry: entry[0])
    return (label, replay) if score >= 0.55 else None


def classify_unmatched_step(step: dict, source_steps: list[dict]) -> dict:
    identity = step_identity(step)
    element = element_of(step)
    sequence = int(step.get("sequence") or 0)
    transitions = transition_signatures(step)
    collection = step.get("selectedCollectionEvidence") or {}
    collection_changed = collection.get("changed") is True
    tag = compact_text(element.get("tag")).lower()
    if identity["action"] == "click" and identity["role"] == "progressbar" and not collection_changed:
        return {
            "classification": "non-interactive-progress-click",
            "disposition": "ignored-with-evidence",
            "evidence": ["ARIA progressbar is a status indicator, not an actionable control", "no recorded collection change"],
        }
    later_steps = [candidate for candidate in source_steps if int(candidate.get("sequence") or 0) > sequence]
    if (
        identity["action"] == "click" and identity["role"] in {"textbox", "combobox"} and not identity["name"]
        and not later_steps and not collection_changed
    ):
        return {
            "classification": "abandoned-terminal-input-focus",
            "disposition": "ignored-with-evidence",
            "evidence": ["recording ends after focusing an unnamed text control", "no input value or collection change was recorded"],
        }
    row_anchor = semantic_text((((element.get("context") or {}).get("row") or {}).get("anchor")))
    if identity["action"] == "click" and not identity["role"] and row_anchor and not collection_changed:
        later_input = next((
            candidate for candidate in later_steps
            if step_identity(candidate)["action"] == "input"
            and page_stage_key(candidate) == page_stage_key(step)
            and row_anchor in {
                semantic_text(element_of(candidate).get("name")),
                semantic_text(element_of(candidate).get("placeholder")),
            }
        ), None)
        if later_input:
            return {
                "classification": "deferred-input-container-focus",
                "disposition": "ignored-with-evidence",
                "evidence": ["the generic click is in the recorded row of a later named input", "the later input occurs on the same page stage"],
            }
    if identity["action"] == "click" and not identity["role"] and (tag.endswith("-input") or tag in {"input", "label"}) and not transitions and not collection_changed:
        return {
            "classification": "focus-noise",
            "disposition": "ignored-with-evidence",
            "evidence": ["non-semantic input wrapper", "no recorded control transition", "no recorded collection change"],
        }
    following = next((candidate for candidate in source_steps if int(candidate.get("sequence") or 0) > sequence), None)
    following_identity = step_identity(following or {})
    if identity["action"] == "click" and identity["role"] in {"textbox", "combobox"} and identity["name"] and not transitions and not collection_changed:
        later_input = next((
            candidate for candidate in source_steps
            if int(candidate.get("sequence") or 0) > sequence
            and step_identity(candidate)["action"] == "input"
            and step_identity(candidate)["role"] == identity["role"]
            and step_identity(candidate)["name"] == identity["name"]
            and page_stage_key(candidate) == page_stage_key(step)
        ), None)
        if later_input:
            return {
                "classification": "deferred-input-focus-noise",
                "disposition": "ignored-with-evidence",
                "evidence": [
                    "the click changes no recorded control or collection state",
                    "a later input targets the same named text control on the same page stage",
                ],
            }
    next_two_steps = later_steps[:2]
    if len(next_two_steps) == 2:
        focus_target, text_entry = next_two_steps
        focus_identity, entry_identity = step_identity(focus_target), step_identity(text_entry)
        row_anchor = semantic_text((((element.get("context") or {}).get("row") or {}).get("anchor")))
        focus_anchor = semantic_text(((((element_of(focus_target).get("context") or {}).get("row") or {}).get("anchor"))))
        has_positive_transition = any(
            compact_text(item.get("kind")) not in {"disappeared", "conditional-field-disappeared"}
            for item in (step.get("controlTransitions") or [])
        )
        if (
            identity["action"] == "click" and not identity["role"] and identity["name"]
            and focus_identity["action"] == "click" and focus_identity["role"] in {"textbox", "combobox"}
            and entry_identity["action"] == "input" and entry_identity["role"] in {"textbox", "combobox"}
            and row_anchor and row_anchor == focus_anchor
            and not has_positive_transition and not collection_changed
        ):
            return {
                "classification": "input-label-focus-noise",
                "disposition": "ignored-with-evidence",
                "evidence": [
                    "the click is on a non-control label/container",
                    "the next click targets a text control in the same recorded row",
                    "the following action inputs text and no positive state transition was recorded",
                ],
            }
    if (
        identity["action"] == "click"
        and following_identity["action"] == "input"
        and int((following or {}).get("sequence") or 0) - sequence <= 2
        and not transitions
        and not collection_changed
        and (
            not identity["role"]
            or identity["role"] in {"textbox", "combobox"}
            or tag in {"input", "label", "textarea"}
        )
    ):
        return {
            "classification": "input-focus-noise",
            "disposition": "ignored-with-evidence",
            "evidence": [
                "the next recorded action inputs into a text control",
                "the preceding click has no recorded control transition",
                "the preceding click has no recorded collection change",
            ],
        }
    same_page_retry = bool(following and compact_text(step.get("url")) == compact_text(following.get("url")))
    before_state = (step.get("observation") or {}).get("before") or {}
    after_state = (step.get("observation") or {}).get("after") or {}
    authoritative_stage_unchanged = (
        before_state.get("wizard", {}).get("currentStep") == after_state.get("wizard", {}).get("currentStep")
        and before_state.get("dialogDepth") == after_state.get("dialogDepth")
    )
    if (
        identity["action"] == "click" and not identity["role"] and identity["name"]
        and following_identity["action"] == "click" and following_identity["role"]
        and following_identity["name"] and following_identity["name"] in identity["name"]
        and int((following or {}).get("sequence") or 0) - sequence <= 2
        and (not transitions or (same_page_retry and authoritative_stage_unchanged)) and not collection_changed
    ):
        return {
            "classification": "redundant-container-click",
            "disposition": "ignored-with-evidence",
            "evidence": [f"next semantic click is {following_identity['role']}:{following_identity['name']}", "same page and no authoritative stage change before semantic retry", "no recorded collection change"],
        }
    return {
        "classification": "review-required",
        "disposition": "preserve-unmatched",
        "evidence": ["insufficient structural evidence to call this focus or container noise"],
    }


def cancelled_toggle_sequence(step: dict, source_steps: list[dict]) -> bool:
    """Detect an adjacent open/close exploration that returns a control to its prior state."""
    identity = step_identity(step)
    if identity["action"] != "click" or identity["role"] not in {"combobox", "button"} or not identity["name"]:
        return False
    ordered = sorted(source_steps, key=lambda item: int(item.get("sequence") or 0))
    index = next((i for i, item in enumerate(ordered) if item is step), -1)
    neighbors = []
    if index > 0: neighbors.append(ordered[index - 1])
    if 0 <= index < len(ordered) - 1: neighbors.append(ordered[index + 1])

    def expanded_transition(candidate: dict) -> tuple[Any, Any] | None:
        for transition in candidate.get("controlTransitions") or []:
            if compact_text(transition.get("kind")) != "state-changed": continue
            before, after = transition.get("before") or {}, transition.get("after") or {}
            if before.get("expanded") != after.get("expanded"):
                return before.get("expanded"), after.get("expanded")
        return None

    current = expanded_transition(step)
    if not current:
        return False
    for neighbor in neighbors:
        if step_identity(neighbor) != identity or page_stage_key(neighbor) != page_stage_key(step):
            continue
        other = expanded_transition(neighbor)
        if other and current[0] == other[1] and current[1] == other[0]:
            return True
    return False


def merge_pair(left: dict, right: dict, score: float) -> dict:
    li, ri = step_identity(left), step_identity(right)
    left_locators, right_locators = accepted_locators(left), accepted_locators(right)
    stable_keys = sorted(set(left_locators) & set(right_locators))
    left_transitions, right_transitions = transition_signatures(left), transition_signatures(right)
    raw_left = compact_text(element_of(left).get("name") or element_of(left).get("accessibleName"))
    raw_right = compact_text(element_of(right).get("name") or element_of(right).get("accessibleName"))
    differences = []
    if raw_left != raw_right:
        differences.append({
            "kind": "accessible-name-changed",
            "recordingA": raw_left,
            "recordingB": raw_right,
            "stableSemanticName": li["name"] if li["name"] == ri["name"] else None,
        })
    only_left = sorted(left_transitions - right_transitions)
    only_right = sorted(right_transitions - left_transitions)
    if only_left or only_right:
        differences.append({"kind": "transition-difference", "onlyA": only_left, "onlyB": only_right})
    step_id = f"XR-A{left.get('sequence')}-B{right.get('sequence')}"
    collection_mechanism = all(
        (step.get("selectedCollectionEvidence") or {}).get("changed") is True
        for step in (left, right)
    )
    stable_locators = []
    for index, key in enumerate(stable_keys, 1):
        locator = dict(left_locators[key])
        locator["evidenceId"] = f"{step_id}-L{index:02d}"
        stable_locators.append(locator)
    return {
        "evidenceStepId": step_id,
        "recordingSequences": {"A": left.get("sequence"), "B": right.get("sequence")},
        "alignmentConfidence": "high" if score >= 0.85 else "medium",
        "identity": li if li == ri else {key: li[key] if li[key] == ri[key] else [li[key], ri[key]] for key in li},
        "stableEvidence": {
            "acceptedLocators": stable_locators,
            "controlTransitions": sorted(left_transitions & right_transitions),
            "uniqueLocatorVerifiedTwice": bool(stable_keys),
            "collectionMechanismVerifiedTwice": collection_mechanism,
        },
        "differences": differences,
        "generationGuidance": {
            "preferCrossRecordingLocators": bool(stable_keys),
            "requiresRuntimeDiagnosticIfNoStableLocator": not bool(stable_keys) and not collection_mechanism,
            "doesNotEstablishBusinessRule": True,
        },
    }


def validate_capture(data: dict, label: str) -> None:
    if data.get("format") != "business-web-flow-capture" or data.get("version") != 4:
        raise ValueError(f"{label} is not a business-web-flow-capture v4 JSON")
    if not isinstance(data.get("steps"), list) or not data["steps"]:
        raise ValueError(f"{label} contains no steps")


def is_text_focus_click(step: dict, source_steps: list[dict]) -> bool:
    identity = step_identity(step)
    if identity["action"] != "click" or identity["role"] not in {"textbox", "combobox"} or identity["name"]:
        return False
    sequence = int(step.get("sequence") or 0)
    following = next((candidate for candidate in source_steps if int(candidate.get("sequence") or 0) > sequence), None)
    following_identity = step_identity(following or {})
    positive_transition = any(
        compact_text(item.get("kind")) not in {"disappeared", "conditional-field-disappeared"}
        for item in (step.get("controlTransitions") or [])
    )
    return bool(
        following and following_identity["action"] == "input"
        and following_identity["role"] in {"textbox", "combobox"}
        and int(following.get("sequence") or 0) - sequence <= 2
        and not positive_transition
        and (step.get("selectedCollectionEvidence") or {}).get("changed") is not True
    )


def merge_recordings(left: dict, right: dict, source_a: str = "recording-a", source_b: str = "recording-b", supplements: list[tuple[str, dict]] | None = None) -> dict:
    validate_capture(left, source_a); validate_capture(right, source_b)
    left_steps = [step for step in left["steps"] if step.get("action") not in NOISE_ACTIONS]
    right_steps = [step for step in right["steps"] if step.get("action") not in NOISE_ACTIONS]
    pairs = align_steps(left_steps, right_steps)
    merged, unmatched, paired_ignored = [], [], []
    for pair in pairs:
        if pair.left is None or pair.right is None:
            step = left_steps[pair.left] if pair.left is not None else right_steps[pair.right]
            unmatched.append({
                "recording": "A" if pair.left is not None else "B",
                "sequence": step.get("sequence"),
                "identity": step_identity(step),
                "reason": "No order-preserving same-condition match; review as recording noise or unstable page behavior",
            })
        else:
            left_step, right_step = left_steps[pair.left], right_steps[pair.right]
            if is_text_focus_click(left_step, left_steps) and is_text_focus_click(right_step, right_steps):
                paired_ignored.append({
                    "recording": "A+B", "sequence": {"A": left_step.get("sequence"), "B": right_step.get("sequence")},
                    "identity": step_identity(left_step), "classification": "paired-input-focus-noise",
                    "disposition": "ignored-with-evidence",
                    "evidence": ["both recordings click an unnamed text control immediately before input", "no positive state transition or collection change"],
                })
            else:
                merged.append(merge_pair(left_step, right_step, pair.score))
    supplemental_matches = []
    remaining_unmatched = []
    ignored_unmatched = list(paired_ignored)
    supplement_steps = []
    for label, capture in supplements or []:
        validate_capture(capture, label)
        supplement_steps.extend((label, step) for step in capture["steps"] if step.get("action") not in NOISE_ACTIONS)
    consumed_supplement_steps: set[tuple[str, int]] = set()
    locator_supplements = []
    semantic_replacements = []
    for merged_step in merged:
        existing = merged_step["stableEvidence"]["acceptedLocators"]
        if any(item.get("type") in {"semantic", "semantic-leaf"} or (item.get("scope") and item.get("target")) for item in existing):
            continue
        sequences = merged_step["recordingSequences"]
        base_step = next((step for step in left_steps if step.get("sequence") == sequences.get("A")), None)
        candidates = [
            (similarity(base_step, step), label, step, nested_semantic_leaf(step))
            for label, step in supplement_steps
            if (label, int(step.get("sequence") or 0)) not in consumed_supplement_steps
        ] if base_step else []
        score, label, supplement_step, strategy = max(candidates, default=(0.0, "", {}, None), key=lambda entry: entry[0])
        if score < 0.55 or not strategy:
            continue
        strategy["evidenceId"] = f"{merged_step['evidenceStepId']}-SUP-L01"
        merged_step["stableEvidence"]["acceptedLocators"].append(strategy)
        merged_step["stableEvidence"]["uniqueLocatorVerifiedTwice"] = True
        merged_step["generationGuidance"]["preferCrossRecordingLocators"] = True
        merged_step["generationGuidance"]["requiresRuntimeDiagnosticIfNoStableLocator"] = False
        locator_supplements.append({
            "evidenceStepId": merged_step["evidenceStepId"], "supplement": label,
            "supplementSequence": supplement_step.get("sequence"), "alignmentScore": round(score, 3),
            "classification": "nested-semantic-leaf-supported-by-targeted-recording",
        })
        consumed_supplement_steps.add((label, int(supplement_step.get("sequence") or 0)))
    for item in unmatched:
        source_steps = left_steps if item["recording"] == "A" else right_steps
        source_step = next((step for step in source_steps if int(step.get("sequence")) == int(item["sequence"])), None)
        if source_step and cancelled_toggle_sequence(source_step, source_steps):
            ignored_unmatched.append({
                **item, "classification": "cancelled-toggle-exploration", "disposition": "ignored-with-evidence",
                "evidence": ["adjacent clicks target the same control", "expanded state opens and returns to its original value without an intervening selection"],
            })
            continue
        replay = supplement_replays_semantic_successor(source_step or {}, source_steps, supplement_steps)
        if replay:
            label, replay_step = replay
            ignored_unmatched.append({
                **item,
                "classification": "redundant-container-click-supported-by-targeted-replay",
                "disposition": "ignored-with-evidence",
                "evidence": [
                    "the next semantic click is contained in the wrapper accessible name",
                    "a targeted recording starts at the same page stage",
                    "the targeted semantic click reproduces the successor observation outcome",
                    f"supplement={label}; sequence={replay_step.get('sequence')}",
                ],
            })
            continue
        source_identity = step_identity(source_step or {})
        if (
            source_step and source_identity["action"] == "click"
            and not source_identity["role"] and not source_identity["name"]
            and not accepted_locators(source_step)
        ):
            grouped: dict[tuple[str, str, str], list[tuple[str, dict]]] = {}
            expected_stage = page_stage_key(source_step)
            expected_outcome = normalized_observation_outcome(source_step)
            for label, candidate in supplement_steps:
                candidate_identity = step_identity(candidate)
                if (
                    candidate_identity["action"] == "click" and candidate_identity["role"] and candidate_identity["name"]
                    and page_stage_key(candidate) == expected_stage
                    and normalized_observation_outcome(candidate) == expected_outcome
                    and accepted_locators(candidate)
                    and (label, int(candidate.get("sequence") or 0)) not in consumed_supplement_steps
                ):
                    key = (candidate_identity["action"], candidate_identity["role"], candidate_identity["name"])
                    grouped.setdefault(key, []).append((label, candidate))
            proven = None
            for identity_key, candidates_for_identity in grouped.items():
                by_label = {}
                for label, candidate in candidates_for_identity:
                    by_label.setdefault(label, candidate)
                if len(by_label) < 2:
                    continue
                chosen = list(by_label.items())[:2]
                stable_keys = set(accepted_locators(chosen[0][1])) & set(accepted_locators(chosen[1][1]))
                if stable_keys:
                    proven = (identity_key, chosen, stable_keys)
                    break
            if proven:
                identity_key, chosen, stable_keys = proven
                evidence_id = f"XR-{item['recording']}{item['sequence']}-SUP"
                stable_locators = []
                first_locators = accepted_locators(chosen[0][1])
                for index, key in enumerate(sorted(stable_keys), 1):
                    locator_item = dict(first_locators[key])
                    locator_item["evidenceId"] = f"{evidence_id}-L{index:02d}"
                    stable_locators.append(locator_item)
                sequences = {"A": None, "B": None}
                sequences[item["recording"]] = item["sequence"]
                merged.append({
                    "evidenceStepId": evidence_id,
                    "recordingSequences": sequences,
                    "alignmentConfidence": "high",
                    "identity": {"action": identity_key[0], "intent": f"点击“{identity_key[2]}”", "role": identity_key[1], "name": identity_key[2]},
                    "stableEvidence": {"acceptedLocators": stable_locators, "controlTransitions": [], "uniqueLocatorVerifiedTwice": True},
                    "differences": [{"kind": "generic-target-replaced-by-semantic-outcome-equivalent", "recordedTarget": item["identity"]}],
                    "generationGuidance": {"preferCrossRecordingLocators": True, "requiresRuntimeDiagnosticIfNoStableLocator": False, "doesNotEstablishBusinessRule": True},
                })
                semantic_replacements.append({
                    "baseRecording": item["recording"], "baseSequence": item["sequence"],
                    "replacementIdentity": {"action": identity_key[0], "role": identity_key[1], "name": identity_key[2]},
                    "proof": [
                        {"supplement": label, "sequence": candidate.get("sequence")}
                        for label, candidate in chosen
                    ],
                    "classification": "semantic-target-proven-by-two-outcome-equivalent-supplements",
                })
                for label, candidate in chosen:
                    consumed_supplement_steps.add((label, int(candidate.get("sequence") or 0)))
                continue
        candidates = [
            (similarity(source_step, step), label, step)
            for label, step in supplement_steps
            if (label, int(step.get("sequence") or 0)) not in consumed_supplement_steps
            and context_compatible(source_step, step)
        ] if source_step else []
        score, label, matched = max(candidates, default=(0.0, "", {}), key=lambda entry: entry[0])
        stable_keys = set(accepted_locators(source_step or {})) & set(accepted_locators(matched)) if matched else set()
        source_equivalent = equivalent_semantic_duplicates(source_step or {})
        matched_equivalent = equivalent_semantic_duplicates(matched or {})
        equivalent_duplicate_proof = bool(
            source_equivalent and matched_equivalent
            and source_equivalent["role"] == matched_equivalent["role"]
            and source_equivalent["name"] == matched_equivalent["name"]
            and source_equivalent["matchCount"] == matched_equivalent["matchCount"]
        )
        matched_identity = step_identity(matched or {})
        if score >= 0.55 and (stable_keys or equivalent_duplicate_proof or (source_identity.get("name") and matched_identity.get("name"))):
            supplemental_record = {
                "baseRecording": item["recording"], "baseSequence": item["sequence"],
                "supplement": label, "supplementSequence": matched.get("sequence"),
                "alignmentScore": round(score, 3), "identity": item["identity"],
                "classification": "supported-by-two-recordings",
            }
            if stable_keys:
                synthetic = merge_pair(source_step, matched, score)
                synthetic["evidenceStepId"] = f"XR-{item['recording']}{item['sequence']}-SUP{matched.get('sequence')}"
                synthetic["recordingSequences"] = {"A": None, "B": None}
                synthetic["recordingSequences"][item["recording"]] = item["sequence"]
                for index, locator_item in enumerate(synthetic["stableEvidence"]["acceptedLocators"], 1):
                    locator_item["evidenceId"] = f"{synthetic['evidenceStepId']}-L{index:02d}"
                synthetic["differences"].append({"kind": "one-sided-action-supported-by-independent-supplement", "supplement": label, "supplementSequence": matched.get("sequence")})
                source_outcome = normalized_observation_outcome(source_step)
                matched_outcome = normalized_observation_outcome(matched)
                dialog_anchor = common_dialog_anchor(source_step, matched)
                source_is_terminal = int(source_step.get("sequence") or 0) == max(int(candidate.get("sequence") or 0) for candidate in source_steps)
                supplement_label_steps = [candidate for candidate_label, candidate in supplement_steps if candidate_label == label]
                matched_is_terminal = bool(supplement_label_steps) and int(matched.get("sequence") or 0) == max(int(candidate.get("sequence") or 0) for candidate in supplement_label_steps)
                if source_is_terminal and matched_is_terminal and source_outcome[:3] == matched_outcome[:3] and source_outcome[0] < 0 and dialog_anchor:
                    synthetic["stableEvidence"]["terminalDialogClosed"] = {
                        "role": "dialog", "name": dialog_anchor, "exact": False,
                        "verifiedBy": [
                            {"recording": item["recording"], "sequence": item["sequence"]},
                            {"supplement": label, "sequence": matched.get("sequence")},
                        ],
                    }
                merged.append(synthetic)
                supplemental_record["promotedToMatchedEvidence"] = synthetic["evidenceStepId"]
            elif equivalent_duplicate_proof:
                evidence_id = f"XR-{item['recording']}{item['sequence']}-SUPEQ{matched.get('sequence')}"
                equivalent_locator = dict(source_equivalent)
                equivalent_locator["evidenceId"] = f"{evidence_id}-L01"
                sequences = {"A": None, "B": None}; sequences[item["recording"]] = item["sequence"]
                synthetic = {
                    "evidenceStepId": evidence_id, "recordingSequences": sequences,
                    "alignmentConfidence": "high", "identity": source_identity,
                    "stableEvidence": {
                        "acceptedLocators": [equivalent_locator], "controlTransitions": [],
                        "uniqueLocatorVerifiedTwice": False, "equivalentSemanticSetVerifiedTwice": True,
                    },
                    "differences": [{"kind": "equivalent-semantic-duplicates", "matchCount": source_equivalent["matchCount"]}],
                    "generationGuidance": {"preferCrossRecordingLocators": True, "requiresRuntimeDiagnosticIfNoStableLocator": False, "doesNotEstablishBusinessRule": True},
                }
                merged.append(synthetic)
                supplemental_record["promotedToMatchedEvidence"] = evidence_id
            supplemental_matches.append(supplemental_record)
            consumed_supplement_steps.add((label, int(matched.get("sequence") or 0)))
        else:
            classification = classify_unmatched_step(source_step or {}, source_steps)
            classified = {**item, **classification}
            if classification["disposition"] == "ignored-with-evidence":
                ignored_unmatched.append(classified)
            else:
                remaining_unmatched.append(classified)
    stable = sum(bool(
        item["stableEvidence"]["acceptedLocators"]
        or item["stableEvidence"].get("collectionMechanismVerifiedTwice")
    ) for item in merged)
    supplemental_collection_evidence = []
    for label, capture in supplements or []:
        ordered = sorted(capture.get("steps", []), key=lambda step: int(step.get("sequence") or 0))
        additions = [
            step for step in ordered
            if step.get("action") == "click" and ((step.get("element") or {}).get("role") == "option")
        ]
        removals = [
            step for step in ordered
            if step.get("action") == "click"
            and (step.get("element") or {}).get("role") == "button"
            and "移除" in semantic_text((step.get("element") or {}).get("name", ""))
            and (step.get("selectedCollectionEvidence") or {}).get("changed")
        ]
        inputs = [
            step for step in ordered
            if step.get("action") == "input"
            and (step.get("selectedCollectionEvidence") or {}).get("before")
        ]
        episode = next((
            (input_step, addition, removal)
            for input_step in inputs
            for addition in additions
            for removal in removals
            if int(input_step.get("sequence") or 0) < int(addition.get("sequence") or 0) < int(removal.get("sequence") or 0)
        ), None)
        if episode:
            input_step, addition, removal = episode
            add_sequence = int(addition.get("sequence") or 0)
            remove_sequence = int(removal.get("sequence") or 0)
            supplemental_collection_evidence.append({
                "source": label,
                "sequences": [int(input_step.get("sequence") or 0), add_sequence, remove_sequence],
                "mutationOrder": "add-before-remove" if add_sequence < remove_sequence else "remove-before-add",
                "input": step_identity(input_step),
                "candidate": step_identity(addition),
                "remove": step_identity(removal),
                "evidenceKind": "targeted-collection-rerecording",
            })
    return {
        "format": "cross-recording-workflow-evidence",
        "version": 1,
        "comparisonMode": "same-initial-state-same-data-same-goal",
        "sources": {"A": source_a, "B": source_b},
        "summary": {
            "matchedSteps": len(merged),
            "unmatchedSteps": len(remaining_unmatched),
            "ignoredNoiseSteps": len(ignored_unmatched),
            "stepsWithCrossRecordingLocator": stable,
            "supplementalRecordings": len(supplements or []),
            "unmatchedResolvedBySupplement": len(supplemental_matches),
            "locatorsResolvedBySupplement": len(locator_supplements),
            "readyForGeneration": not remaining_unmatched and stable == len(merged),
        },
        "matchedSteps": merged,
        "supplementalMatches": supplemental_matches,
        "supplementalLocatorMatches": locator_supplements,
        "supplementalCollectionEvidence": supplemental_collection_evidence,
        "semanticReplacementMatches": semantic_replacements,
        "ignoredUnmatchedSteps": ignored_unmatched,
        "unmatchedSteps": remaining_unmatched,
        "limitations": [
            "Repeated same-condition recordings improve fact confidence but do not prove append/replace or other business rules.",
            "Differences must not be silently normalized; unresolved differences remain diagnostic candidates.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge two same-condition business workflow captures")
    parser.add_argument("recording_a", type=Path)
    parser.add_argument("recording_b", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--supplement", type=Path, action="append", default=[], help="Optional targeted rerecording; may be provided more than once")
    args = parser.parse_args()
    left = json.loads(args.recording_a.read_text(encoding="utf-8"))
    right = json.loads(args.recording_b.read_text(encoding="utf-8"))
    supplements = [(str(path.resolve()), json.loads(path.read_text(encoding="utf-8"))) for path in args.supplement]
    result = merge_recordings(left, right, str(args.recording_a.resolve()), str(args.recording_b.resolve()), supplements)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = result["summary"]
    print(f"已生成：{args.output.resolve()}")
    print(f"匹配步骤={summary['matchedSteps']}，未匹配步骤={summary['unmatchedSteps']}，补录解决={summary['unmatchedResolvedBySupplement']}，双录制稳定定位器步骤={summary['stepsWithCrossRecordingLocator']}")
    return 0 if summary["matchedSteps"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
