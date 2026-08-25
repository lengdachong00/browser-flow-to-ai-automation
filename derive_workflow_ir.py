"""Conservatively derive the first platform-neutral workflow IR operations from recordings."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from merge_same_condition_recordings import ICON_WORDS, accepted_locators, compact_text, semantic_text
from workflow_ir_compiler import validate_ir


ARIA_ROLES = {
    "alert", "button", "checkbox", "combobox", "dialog", "form", "grid", "gridcell", "group",
    "heading", "link", "list", "listbox", "listitem", "main", "menu", "menuitem", "option",
    "radio", "region", "row", "rowheader", "searchbox", "switch", "tab", "table", "textbox",
}


def clean_control_name(value: str) -> str:
    return re.sub(r"^(?:check_box(?:_outline_blank)?|radio_button_(?:checked|unchecked))\s+", "", semantic_text(value)).strip()


def has_repeated_semantic_name(value: str) -> bool:
    words = [word for word in compact_text(value).split() if word not in ICON_WORDS]
    return bool(words) and len(words) % 2 == 0 and words[: len(words) // 2] == words[len(words) // 2 :]


def locator(role: str, name: str, evidence_id: str = "", exact: bool = True) -> dict:
    normalized_role = {"tr": "row", "li": "listitem", "section": "region", "fieldset": "group"}.get(role, role)
    result = {"name": semantic_text(name), "exact": exact}
    if normalized_role in ARIA_ROLES:
        result["role"] = normalized_role
    else:
        result["by"] = "aria-label"
    if evidence_id:
        result["evidenceId"] = evidence_id
    return result


def collection_scope_locator(role: str, name: str) -> dict:
    raw = compact_text(name)
    # Container names often concatenate their heading, icon glyph names,
    # controls and a live member count. Prefer the heading-like prefix when it
    # is structurally available, and use substring matching for mutable scopes.
    anchor = re.split(r"\b(?:help_outline|radio_button_checked|radio_button_unchecked|check_box|check_box_outline_blank|search)\b", raw, maxsplit=1)[0].strip()
    has_dynamic_count = bool(re.search(r"\(\d+\)?\s*$", raw))
    if len(anchor) >= 4 and (anchor != raw or has_dynamic_count):
        return locator(role, anchor, exact=False)
    return locator(role, raw)


def _overlap(left: str, right: str) -> bool:
    left, right = clean_control_name(left), clean_control_name(right)
    return any(left[i:j] in right for i in range(len(left)) for j in range(i + 2, len(left) + 1))


def _template(name: str, value: str) -> str:
    return semantic_text(name).replace(semantic_text(value), "{value}", 1)


def _collection_item_value(item: dict) -> str:
    value = semantic_text(item.get("value", ""))
    if value:
        return value
    name = semantic_text((item.get("item") or {}).get("name", ""))
    remove_name = semantic_text((item.get("removeControl") or {}).get("name", ""))
    if remove_name:
        name = name.replace(remove_name, " ")
    name = re.sub(r"\b(?:打开下拉菜单|open dropdown menu)\b", " ", name, flags=re.I)
    return compact_text(name)


def _row_action_strategy(step: dict | None) -> dict | None:
    for strategy in (((step or {}).get("locatorEvidence") or {}).get("scopedStrategies") or []):
        if strategy.get("accepted") and strategy.get("kind") == "business-row-action" and strategy.get("scope") and strategy.get("target"):
            return strategy
    return None


def _scope_identity(item: dict) -> tuple[str, str]:
    scope = item.get("scope") or {}
    return locator(scope.get("role", ""), scope.get("name", "")).get("role", ""), semantic_text(scope.get("name", ""))


def _has_collection_reveal_scroll(recording: dict, sequences: set[int], distance: int = 2) -> bool:
    """Return whether collection evidence contains or immediately follows a non-window reveal scroll."""
    first_sequence = min(sequences)
    return any(
        step.get("action") == "scroll"
        and not (step.get("details") or {}).get("isWindow")
        and (
            int(step.get("sequence") or 0) in sequences
            or 0 < first_sequence - int(step.get("sequence") or 0) <= distance
        )
        and int((step.get("details") or {}).get("top") or 0) > 0
        for step in recording.get("steps", [])
    )


def _has_target_reveal_scroll(recording: dict, sequence: int, distance: int = 8) -> bool:
    """Return whether a nearby non-window scroll revealed a later recorded target."""
    return any(
        step.get("action") == "scroll"
        and not (step.get("details") or {}).get("isWindow")
        and 0 < sequence - int(step.get("sequence") or 0) <= distance
        and int((step.get("details") or {}).get("top") or 0) > 0
        for step in recording.get("steps", [])
    )


def _aligned_operation_order(sequences: dict, matched_steps: list[dict], fallback: float) -> float:
    """Project a B-only supported action onto the primary A recording timeline."""
    if sequences.get("A") is not None:
        return float(sequences["A"])
    b_sequence = sequences.get("B")
    if b_sequence is None:
        return fallback
    anchors = sorted(
        (
            (float(item["recordingSequences"]["B"]), float(item["recordingSequences"]["A"]))
            for item in matched_steps
            if (item.get("recordingSequences") or {}).get("A") is not None
            and (item.get("recordingSequences") or {}).get("B") is not None
        ),
        key=lambda item: item[0],
    )
    before = next((item for item in reversed(anchors) if item[0] <= float(b_sequence)), None)
    after = next((item for item in anchors if item[0] >= float(b_sequence)), None)
    if before and after and after[0] != before[0]:
        ratio = (float(b_sequence) - before[0]) / (after[0] - before[0])
        return before[1] + ratio * (after[1] - before[1])
    if before:
        return before[1] + (float(b_sequence) - before[0])
    if after:
        return after[1] - (after[0] - float(b_sequence))
    return float(b_sequence)


def _stable_semantic_locator(step: dict) -> dict | None:
    for item in ((step.get("stableEvidence") or {}).get("acceptedLocators") or []):
        if item.get("type") == "semantic-equivalent-set" and item.get("equivalentByExactAccessibleName") and item.get("verifiedAtRecording"):
            result = locator(item.get("role", ""), item.get("name", ""), item.get("evidenceId", ""))
            result["equivalentMatchesAllowed"] = True
            result["recordedEquivalentMatchCount"] = int(item.get("matchCount") or 0)
            return result
        if item.get("type") == "semantic-leaf" and item.get("leaf") and item.get("verifiedAtRecording"):
            result = locator(item.get("role", ""), item.get("name", ""), item.get("evidenceId", ""))
            result["leaf"] = True
            return result
        if item.get("type") != "semantic" or not item.get("verifiedAtRecording") or item.get("matchCount") != 1 or not item.get("matchedRecordedTarget"):
            continue
        match = re.fullmatch(r'role=([^;]+);\s*name="(.*)"', item.get("value", ""))
        if match and match.group(1) and match.group(2):
            result = locator(match.group(1), match.group(2), item.get("evidenceId", ""))
            if has_repeated_semantic_name(match.group(2)):
                # Responsive/component duplication can render the same internal
                # title+description once or multiple times. Preserve the full
                # discriminative phrase, allow repetition around it, and rely on
                # the compiler's mandatory runtime uniqueness check.
                result["exact"] = False
                result["compositeNameMayRepeat"] = True
            return result
    return None


def _role_names(value, role: str) -> set[str]:
    names: set[str] = set()
    if isinstance(value, dict):
        if value.get("role") == role:
            name = semantic_text(value.get("accessibleName") or value.get("name") or value.get("text"))
            if name:
                names.add(name)
        for child in value.values():
            names.update(_role_names(child, role))
    elif isinstance(value, list):
        for child in value:
            names.update(_role_names(child, role))
    return names


def _stable_scope_descendant_anchor(recording_a: dict, recording_b: dict, sequences: dict, scope: dict, target: dict) -> dict | None:
    """Find a sibling/descendant observed in both recordings that proves an unnamed scope.

    Some recorders expose a container name by concatenating descendant text even
    though the accessibility API reports the container itself as unnamed.  The
    action that opened the container usually records its child roles in mutation
    evidence.  Only a descendant seen in both recordings is accepted here.
    """
    target_role = target.get("role")
    target_name = semantic_text(target.get("businessName") or target.get("name"))
    scope_name = semantic_text(scope.get("name"))
    if not target_role or not scope_name or target_name not in scope_name:
        return None

    def observed(recording: dict, sequence: int | None) -> set[str]:
        prior = [step for step in recording.get("steps", []) if int(step.get("sequence") or 0) < int(sequence or 0)]
        if not prior:
            return set()
        opener = max(prior, key=lambda step: int(step.get("sequence") or 0))
        return {
            name for name in _role_names((opener.get("observation") or {}).get("mutations") or [], target_role)
            if name != target_name and name in scope_name
        }

    stable = observed(recording_a, sequences.get("A")) & observed(recording_b, sequences.get("B"))
    if not stable:
        return None
    # Prefer the most specific stable descendant, with deterministic tie-breaking.
    anchor_name = sorted(stable, key=lambda name: (-len(name), name))[0]
    return locator(target_role, anchor_name)


def _stable_form_label_anchor(recording_a: dict, recording_b: dict, sequences: dict) -> dict | None:
    """Separate a labelled form control's stable label from its current value."""
    def derive(recording: dict, sequence: int | None) -> tuple[str, str] | None:
        step = next((item for item in recording.get("steps", []) if item.get("sequence") == sequence), None)
        element = (step or {}).get("element") or {}
        role = element.get("role")
        raw_name = compact_text(element.get("name"))
        current_text = compact_text(element.get("text"))
        if role not in {"combobox", "textbox", "searchbox"} or not element.get("ariaLabelledBy") or not raw_name or not current_text:
            return None
        remainder = raw_name.replace(current_text, " ")
        label = semantic_text(remainder)
        if not label or label == semantic_text(raw_name):
            return None
        return role, label

    left = derive(recording_a, sequences.get("A"))
    right = derive(recording_b, sequences.get("B"))
    if not left or left != right:
        return None
    result = locator(left[0], left[1], exact=False)
    result["formLabelAnchor"] = True
    return result


def _paired_recording_semantic_locator(left: dict, right: dict) -> dict | None:
    left_locators = accepted_locators(left)
    right_locators = accepted_locators(right)
    for key in set(left_locators) & set(right_locators):
        item = left_locators[key]
        if item.get("type") != "semantic" or not item.get("verifiedAtRecording") or item.get("matchCount") != 1 or not item.get("matchedRecordedTarget"):
            continue
        match = re.fullmatch(r'role=([^;]+);\s*name=(.+)', item.get("value", ""))
        if not match:
            continue
        try:
            name = json.loads(match.group(2))
        except json.JSONDecodeError:
            continue
        if match.group(1) and name:
            return locator(match.group(1), name)
    return None


def _input_row_anchor(recording: dict, step: dict) -> tuple[str, list[int]] | None:
    element = step.get("element") or {}
    center = ((element.get("context") or {}).get("dialogRelativeCenter") or {})
    y = center.get("y")
    if y is None:
        return None
    sequence = int(step.get("sequence") or 0)
    typed = semantic_text((step.get("details") or {}).get("value") or element.get("name"))
    candidates = []
    for prior in recording.get("steps", []):
        prior_sequence = int(prior.get("sequence") or 0)
        if not (0 < sequence - prior_sequence <= 4):
            continue
        if prior.get("action") != "click":
            continue
        prior_element = prior.get("element") or {}
        prior_center = ((prior_element.get("context") or {}).get("dialogRelativeCenter") or {})
        anchor = semantic_text((((prior_element.get("context") or {}).get("row") or {}).get("anchor")))
        if prior_center.get("y") is None or abs(float(prior_center["y"]) - float(y)) > 0.01:
            continue
        if not anchor or anchor == typed or len(anchor) > 100:
            continue
        candidates.append((prior_sequence, anchor))
    if not candidates:
        return None
    latest_sequence, anchor = max(candidates)
    support = [prior_sequence for prior_sequence, candidate_anchor in candidates if candidate_anchor == anchor]
    return anchor, support


def _collection_groups(recording: dict) -> list[dict]:
    steps_by_sequence = {step.get("sequence"): step for step in recording.get("steps", [])}
    groups = []
    for confirmation in recording.get("businessConfirmations", []):
        if confirmation.get("topic") != "collection-semantics" or confirmation.get("answer") != "replace-exactly":
            continue
        confirmed_sequences = [int(seq) for seq in confirmation.get("stepSequences", []) if seq in steps_by_sequence]
        all_steps = recording.get("steps", [])
        target_scope = semantic_text(confirmation.get("target", ""))
        scope_steps = []
        for step in all_steps:
            collection_evidence = step.get("selectedCollectionEvidence") or {}
            items = [
                item for side in ("before", "after")
                for item in (collection_evidence.get(side) or [])
            ]
            # A recorder observation can continue carrying an unchanged selected
            # collection into a later navigation click.  Presence alone is not
            # evidence that the click belongs to the collection operation.
            # Seed a group only from an observed collection change; nearby input
            # and add/remove actions are recovered below from the bounded range.
            observed_change = collection_evidence.get("changed") is True or (
                collection_evidence.get("before") != collection_evidence.get("after")
            )
            if observed_change and any(
                semantic_text((item.get("scope") or {}).get("name", "")) == target_scope
                for item in items
            ):
                scope_steps.append(step)
        selected_sequences = {int(step["sequence"]) for step in scope_steps}
        # A delayed observation may land on a passive scroll or later click.
        # Link it backwards only to a nearby typed value that is proven as a
        # member of this exact scope, and include the intervening add action.
        ordered = {int(step["sequence"]): step for step in all_steps}
        for evidence_step in scope_steps:
            evidence_sequence = int(evidence_step["sequence"])
            values = {
                _collection_item_value(item)
                for side in ("before", "after")
                for item in ((evidence_step.get("selectedCollectionEvidence") or {}).get(side) or [])
                if semantic_text((item.get("scope") or {}).get("name", "")) == target_scope
            }
            for prior_sequence in range(evidence_sequence - 1, max(0, evidence_sequence - 4), -1):
                prior = ordered.get(prior_sequence)
                if not prior:
                    continue
                typed = semantic_text((prior.get("details") or {}).get("value", ""))
                if prior.get("action") == "input" and typed and typed in values:
                    selected_sequences.update(range(prior_sequence, evidence_sequence + 1))
                    break
        if selected_sequences:
            steps = [step for step in all_steps if int(step.get("sequence", -1)) in selected_sequences]
        elif confirmed_sequences:
            steps = [steps_by_sequence[seq] for seq in confirmed_sequences]
        else:
            steps = []
        close_overlay = any(
            step.get("observation", {}).get("before", {}).get("component", {}).get("overlayOpen") is True
            and step.get("observation", {}).get("after", {}).get("component", {}).get("overlayOpen") is False
            for step in steps
        )
        if steps:
            next_step = ordered.get(max(int(step["sequence"]) for step in steps) + 1)
            if (
                next_step
                # Closing a collection overlay may be represented by a click on
                # its non-semantic backdrop/selected-value container.  A semantic
                # control (for example a navigation button) remains its own
                # workflow action even if that click also closes the overlay.
                and not (next_step.get("element") or {}).get("role")
                and next_step.get("observation", {}).get("before", {}).get("component", {}).get("overlayOpen") is True
                and next_step.get("observation", {}).get("after", {}).get("component", {}).get("overlayOpen") is False
            ):
                steps.append(next_step); selected_sequences.add(int(next_step["sequence"])); close_overlay = True
        raw_evidence_items = [
            item for step in steps for side in ("before", "after")
            for item in (step.get("selectedCollectionEvidence") or {}).get(side, [])
        ]
        evidence_items = [{**item, "value": _collection_item_value(item)} for item in raw_evidence_items if _collection_item_value(item)]
        scoped = next((item for item in evidence_items if (item.get("scope") or {}).get("name")), None)
        scope_identity = _scope_identity(scoped or {})
        scoped_items = [item for item in evidence_items if _scope_identity(item) == scope_identity] if scoped else []
        removable = next((item for item in scoped_items if (item.get("removeControl") or {}).get("name")), None)
        input_step = next((step for step in steps if step.get("action") == "input" and (step.get("element") or {}).get("name")), None)
        add_step = next((
            step for step in reversed(steps)
            if step.get("action") == "click"
            and (step.get("element") or {}).get("role") == "button"
            and not re.search(r"^(?:移除|删除|remove|delete)", " ".join(filter(None, ((step.get("element") or {}).get("ariaLabel"), (step.get("element") or {}).get("name")))), re.I)
        ), None)
        candidate_step = next((
            step for step in reversed(steps)
            if step.get("action") == "click"
            and (step.get("element") or {}).get("role") in {"option", "menuitem"}
            and (step.get("element") or {}).get("name")
        ), None)
        row_action = _row_action_strategy(add_step)
        final_values = []
        initial_values = []
        for step in steps:
            before = [item for item in ((step.get("selectedCollectionEvidence") or {}).get("before") or []) if _scope_identity(item) == scope_identity]
            if before and not initial_values:
                initial_values = [_collection_item_value(item) for item in before if _collection_item_value(item)]
            after = [item for item in ((step.get("selectedCollectionEvidence") or {}).get("after") or []) if _scope_identity(item) == scope_identity]
            if after:
                final_values = [_collection_item_value(item) for item in after if _collection_item_value(item)]
        groups.append({
            "confirmation": confirmation, "steps": steps, "sequences": {step.get("sequence") for step in steps},
            "items": scoped_items, "scopeItem": scoped, "removableItem": removable,
            "inputStep": input_step, "addStep": add_step, "finalValues": list(dict.fromkeys(final_values)),
            "candidateStep": candidate_step,
            "initialValues": list(dict.fromkeys(initial_values)),
            "rowAction": row_action,
            "closeOverlay": close_overlay,
        })
    return _coalesce_collection_groups(groups)


def _coalesce_collection_groups(groups: list[dict]) -> list[dict]:
    """Join consecutive export confirmations that are snapshots of one collection.

    The recorder may ask for collection semantics before, during, and after a
    replacement.  Dynamic member text changes the container accessible name,
    so identity is anchored by the stable input control contained in that same
    scope.  Final membership is recovered only from structurally observed
    member values that also occur in the last user-confirmed snapshot.
    """
    control_names = {
        semantic_text(((group.get("inputStep") or {}).get("element") or {}).get("name"))
        for group in groups if (group.get("inputStep") or {}).get("element")
    }
    control_names.discard("")

    def key(group: dict) -> tuple[str, str] | None:
        scope = ((group.get("scopeItem") or {}).get("scope") or {})
        target = semantic_text((group.get("confirmation") or {}).get("target", ""))
        direct = semantic_text(((group.get("inputStep") or {}).get("element") or {}).get("name"))
        control = direct or next((name for name in sorted(control_names, key=len, reverse=True) if name in target), "")
        return (locator(scope.get("role", ""), "x").get("role", ""), control) if scope.get("role") and control else None

    buckets: list[list[dict]] = []
    bucket_keys: list[tuple[str, str] | None] = []
    for group in groups:
        group_key = key(group)
        if group_key and group_key in bucket_keys:
            buckets[bucket_keys.index(group_key)].append(group)
        else:
            bucket_keys.append(group_key)
            buckets.append([group])

    result = []
    for bucket in buckets:
        if len(bucket) == 1:
            result.append(bucket[0]); continue
        ordered_groups = sorted(bucket, key=lambda item: min(item.get("sequences") or {10**9}))
        all_steps = sorted(
            {int(step.get("sequence")): step for group in ordered_groups for step in group.get("steps") or []}.values(),
            key=lambda step: int(step.get("sequence") or 0),
        )
        all_items = [item for group in ordered_groups for item in group.get("items") or []]
        known_values = list(dict.fromkeys([
            *[_collection_item_value(item) for item in all_items if _collection_item_value(item)],
            *[
                semantic_text(((group.get("candidateStep") or {}).get("element") or {}).get("name"))
                for group in ordered_groups
                if ((group.get("candidateStep") or {}).get("element") or {}).get("name")
            ],
            *[value for group in ordered_groups for value in (group.get("initialValues") or []) if value],
            *[value for group in ordered_groups for value in (group.get("finalValues") or []) if value],
        ]))
        last_confirmation = ordered_groups[-1].get("confirmation") or {}
        last_target = semantic_text(last_confirmation.get("target", ""))
        final_values = [value for value in known_values if value in last_target]
        initial_values = next((group.get("initialValues") for group in ordered_groups if group.get("initialValues")), [])
        result.append({
            "confirmation": last_confirmation,
            "steps": all_steps,
            "sequences": {int(step.get("sequence")) for step in all_steps},
            "items": all_items,
            "scopeItem": next((group.get("scopeItem") for group in ordered_groups if group.get("scopeItem")), None),
            "removableItem": next((group.get("removableItem") for group in ordered_groups if group.get("removableItem")), None),
            "inputStep": next((group.get("inputStep") for group in ordered_groups if group.get("inputStep")), None),
            "addStep": next((group.get("addStep") for group in ordered_groups if group.get("addStep")), None),
            "candidateStep": next((group.get("candidateStep") for group in ordered_groups if group.get("candidateStep")), None),
            "initialValues": initial_values,
            "finalValues": final_values,
            "rowAction": next((group.get("rowAction") for group in ordered_groups if group.get("rowAction")), None),
            "closeOverlay": any(group.get("closeOverlay") for group in ordered_groups),
            "coalescedConfirmations": len(ordered_groups),
        })
    return result


def _page_identity(value: str) -> tuple[str, str, str]:
    parsed = urlsplit(value or "")
    return parsed.scheme, parsed.netloc, parsed.path


def _mechanism_signature(group: dict) -> tuple:
    removable = group.get("removableItem") or {}
    value = removable.get("value", "")
    scope = removable.get("scope") or {}
    item = removable.get("item") or {}
    remove = removable.get("removeControl") or {}
    input_element = ((group.get("inputStep") or {}).get("element") or {})
    add_element = ((group.get("addStep") or {}).get("element") or {})
    candidate_element = ((group.get("candidateStep") or {}).get("element") or {})
    return (
        locator(scope.get("role", ""), scope.get("name", "")).get("role"), scope.get("name"),
        locator(item.get("role", ""), item.get("name", "")).get("role"), _template(remove.get("name", ""), value),
        input_element.get("role"), input_element.get("name"),
        "candidate" if candidate_element else "button",
        candidate_element.get("role") or add_element.get("role"),
        _template(candidate_element.get("name", ""), (group.get("finalValues") or [""])[-1]) if candidate_element else add_element.get("name"),
        bool(group.get("rowAction")),
    )


def _classification_failures(group: dict, paired: dict) -> list[str]:
    failures = []
    for label, candidate in (("A", group), ("B", paired)):
        steps = candidate.get("steps") or []
        removable = candidate.get("removableItem") or {}
        item_role = locator((removable.get("item") or {}).get("role", ""), "x").get("role")
        scope_role = locator((removable.get("scope") or {}).get("role", ""), "x").get("role")
        if item_role not in {"listitem", "row"}:
            failures.append(f"recording {label}: selected member is not a repeatable listitem/row")
        if scope_role in {"listbox", "menu"}:
            failures.append(f"recording {label}: selected collection is a candidate overlay")
        identities = {_page_identity(step.get("url", "")) for step in steps if step.get("url")}
        if len(identities) > 1:
            failures.append(f"recording {label}: navigation occurred during alleged collection mutation")
        input_value = semantic_text(((candidate.get("inputStep") or {}).get("details") or {}).get("value", ""))
        final_values = {semantic_text(value) for value in candidate.get("finalValues") or []}
        if not input_value or input_value not in final_values:
            failures.append(f"recording {label}: typed value is not proven as a selected member")
        initial = {semantic_text(value) for value in candidate.get("initialValues") or []}
        if not initial and not final_values:
            failures.append(f"recording {label}: no readable member set before or after")
    if _mechanism_signature(group) != _mechanism_signature(paired):
        failures.append("recordings A/B disagree on collection scope or add/remove mechanism")
    return failures


def derive_ir(recording_a: dict, recording_b: dict, cross: dict, control_state_confirmations: list[dict] | None = None) -> dict:
    operations: list[dict] = []
    unresolved: list[dict] = []
    rejected_hypotheses: list[dict] = []
    seen = set()

    def append(operation: dict, order: float) -> None:
        base = operation["id"]
        suffix = 2
        existing = {item["id"] for item in operations}
        while operation["id"] in existing:
            operation["id"] = f"{base}-{suffix}"
            suffix += 1
        operation["_order"] = order
        operations.append(operation)

    collection_groups_a = _collection_groups(recording_a)
    collection_groups_b = _collection_groups(recording_b)
    consumed_a: set[int] = set()
    consumed_b: set[int] = set()
    for index, group in enumerate(collection_groups_a, 1):
        scope_item = group.get("scopeItem") or {}
        scope = scope_item.get("scope") or {}
        paired = next((candidate for candidate in collection_groups_b if (candidate.get("confirmation") or {}).get("target") == (group.get("confirmation") or {}).get("target")), None)
        if paired:
            classification_failures = _classification_failures(group, paired)
            if classification_failures:
                rejected_hypotheses.append({
                    "target": (group.get("confirmation") or {}).get("target"),
                    "reason": "collection classification gate rejected the structural lookalike",
                    "counterEvidence": classification_failures,
                    "recordingSequences": {"A": sorted(group["sequences"]), "B": sorted(paired["sequences"])},
                })
                continue
        missing = [name for name, value in {
            "cross-recording collection": paired, "collection scope": scope.get("name"),
            "selected item reader": (group.get("removableItem") or {}).get("item"),
            "remove control": (group.get("removableItem") or {}).get("removeControl"),
            "input control": group.get("inputStep"),
            "add mechanism": group.get("addStep") or group.get("candidateStep"),
        }.items() if not value]
        if missing:
            unresolved.append({
                "target": (group.get("confirmation") or {}).get("target"),
                "reason": "exact collection lacks required evidence",
                "missingEvidence": missing,
                "recordingSequences": sorted(group.get("sequences") or []),
            })
            continue
        paired_missing = [name for name, value in {
            "collection scope": ((paired.get("scopeItem") or {}).get("scope") or {}).get("name"),
            "selected item reader": (paired.get("removableItem") or {}).get("item"),
            "remove control": (paired.get("removableItem") or {}).get("removeControl"),
            "input control": paired.get("inputStep"),
            "add mechanism": paired.get("addStep") or paired.get("candidateStep"),
        }.items() if not value]
        if paired_missing:
            unresolved.append({
                "target": (group.get("confirmation") or {}).get("target"),
                "reason": "second recording lacks required exact-collection evidence",
                "missingEvidence": paired_missing,
                "recordingSequences": sorted(paired.get("sequences") or []),
            })
            continue
        removable = group["removableItem"]
        value = removable["value"]
        item_spec = removable["item"]
        remove_spec = removable["removeControl"]
        input_element = group["inputStep"]["element"]
        candidate_element = (group.get("candidateStep") or {}).get("element")
        candidate_value = (group.get("finalValues") or [candidate_element.get("name") if candidate_element else ""])[-1]
        candidate_template = _template(candidate_element["name"], candidate_value) if candidate_element else ""
        # Selecting a candidate is itself the add mechanism. An earlier button
        # in the same episode may be a removal or mode action and must not be
        # compiled as a second add click.
        add_element = None if candidate_element else (group.get("addStep") or {}).get("element")
        row_action = group.get("rowAction")
        final_value = (group.get("finalValues") or [value])[-1]
        row_scope = (row_action or {}).get("scope") or {}
        candidate_scope_evidence = None
        if row_action:
            candidate_scope_evidence = locator(row_scope.get("role", "row"), _template(row_scope.get("businessAnchor") or row_scope.get("name", final_value), final_value))
            candidate_scope_evidence["exact"] = False
        order = min(group["sequences"])
        opener = next((
            matched for matched in cross.get("matchedSteps", [])
            if (matched.get("identity") or {}).get("action") == "click"
            and (matched.get("recordingSequences") or {}).get("A") in group["sequences"]
            and (matched.get("recordingSequences") or {}).get("B") in paired["sequences"]
            and any(
                "appeared" in transition and semantic_text(input_element.get("name", "")) in semantic_text(transition)
                for transition in ((matched.get("stableEvidence") or {}).get("controlTransitions") or [])
            )
        ), None)
        opener_locator = _stable_semantic_locator(opener or {})
        supplemented_orders = {
            item.get("mutationOrder") for item in cross.get("supplementalCollectionEvidence", [])
            if item.get("mutationOrder")
        }
        mutation_order = "add-before-remove" if "add-before-remove" in supplemented_orders else ("add-before-remove" if candidate_element else "remove-before-add")
        collection_operation = {
            "id": f"exact-collection-{index}", "operation": "set-exact-collection",
            "target": collection_scope_locator(scope.get("role", "region"), scope["name"]),
            "configKey": f"collection_{index}", "risk": "reversible",
            "mutationOrder": mutation_order,
            **({"supplementalCollectionEvidence": sorted(supplemented_orders)} if supplemented_orders else {}),
            "evidence": {
                "selectedItem": locator(item_spec.get("role", "listitem"), _template(item_spec.get("name", value), value)),
                "removeControl": {
                    **locator(remove_spec.get("role", "button"), _template(remove_spec["name"], value), exact=False),
                    "operationNameMayAppendValue": True,
                },
                "input": locator(input_element.get("role", "textbox"), input_element["name"]),
                "containerAnchor": locator(input_element.get("role", "textbox"), input_element["name"]),
                **({"addControl": locator(add_element.get("role", "button"), add_element["name"])} if add_element else {}),
                **({"candidate": locator(candidate_element.get("role", "option"), candidate_template, exact=candidate_template == "{value}")} if candidate_element else {}),
                **({"inputOwner": "page", "closeCandidateOverlay": True} if candidate_element and (group.get("closeOverlay") or paired.get("closeOverlay")) else {"inputOwner": "page"}),
                **({"openControl": opener_locator} if opener_locator else {}),
                **({
                    "candidateScope": candidate_scope_evidence,
                    "addControlOwner": "candidate",
                } if row_action else {}),
            },
            "observedTargetValues": group.get("finalValues") or [],
            "businessConfirmation": "replace-exactly",
            "classificationEvidence": {
                "repeatableSelectedMembers": True,
                "typedValueBecameSelectedMember": True,
                "candidateOverlaySeparatedFromSelectedCollection": True,
                "navigationCounterEvidence": False,
                "crossRecordingMechanismStable": True,
            },
            "recordingSequences": {"A": sorted(group["sequences"]), "B": sorted(paired["sequences"])},
        }
        if (
            _has_collection_reveal_scroll(recording_a, set(group["sequences"]))
            and _has_collection_reveal_scroll(recording_b, set(paired["sequences"]))
        ):
            collection_operation["revealByScrolling"] = True
            collection_operation["revealEvidence"] = "paired-non-window-scroll-before-target"
        append(collection_operation, float(order))
        consumed_a.update(group["sequences"]); consumed_b.update(paired["sequences"])

    for step in cross.get("matchedSteps", []):
        identity = step.get("identity") or {}
        if identity.get("action") not in {"click", "check", "uncheck"} or not isinstance(identity.get("role"), str) or not isinstance(identity.get("name"), str):
            continue
        scoped_candidates = [
            item for item in (step.get("stableEvidence") or {}).get("acceptedLocators", [])
            if item.get("scope") and item.get("target")
        ]
        # A business-row-action has a recorder-proven identity separated from
        # mutable summary/action cells. Prefer it over a full concatenated row.
        business_row_scope = next((item for item in scoped_candidates if item.get("kind") == "business-row-action"), None)
        scoped = business_row_scope or next(iter(scoped_candidates), None)
        sequences = step.get("recordingSequences") or {}
        if sequences.get("A") in consumed_a or sequences.get("B") in consumed_b:
            continue
        stable_semantic = _stable_semantic_locator(step)
        if not scoped and not stable_semantic:
            unresolved.append({"evidenceStepId": step.get("evidenceStepId"), "reason": "click has no stable cross-recording scope"})
            continue
        key = (step.get("evidenceStepId"), "click")
        if key in seen:
            continue
        seen.add(key)
        order = _aligned_operation_order(sequences, cross.get("matchedSteps", []), float(len(operations) + 1))
        if identity.get("action") in {"check", "uncheck"}:
            if identity.get("role") not in {"checkbox", "radio"} or (not stable_semantic and not scoped):
                unresolved.append({"evidenceStepId": step.get("evidenceStepId"), "reason": "control-state action lacks stable semantic target"})
                continue
            control_operation = {
                "id": f"{step.get('evidenceStepId') or 'control'}-s{int(order)}",
                "operation": "ensure-control-state",
                "desiredState": "checked" if identity.get("action") == "check" else "unchecked",
                "risk": "reversible", "recordingSequences": sequences,
                "crossRecordingUniqueness": True,
            }
            if business_row_scope or not stable_semantic:
                scope, target = scoped["scope"], scoped["target"]
                control_operation["scope"] = locator(scope.get("role", "region"), scope.get("businessAnchor") or scope.get("name", ""), scoped.get("evidenceId", ""))
                control_operation["target"] = locator(target.get("role", identity["role"]), target.get("businessName") or target.get("name") or identity["name"], scoped.get("evidenceId", ""))
            else:
                control_operation["target"] = stable_semantic
            append(control_operation, order)
            continue
        operation = {
            "id": f"{step.get('evidenceStepId') or 'click'}-s{int(order)}",
            "operation": "click-in-scope",
            # A click may create or remove business state. Until risk evidence is
            # available, compile it through the conservative side-effect path.
            "risk": "side-effect",
            "recordingSequences": sequences,
        }
        # A scope captured around a control is supporting evidence, not always
        # part of its identity.  Prefer an independently unique semantic target
        # proven in both recordings.  Keep scope when uniqueness depends on it,
        # and always keep a recorder-derived business row scope.
        if business_row_scope or not stable_semantic:
            scope, target = scoped["scope"], scoped["target"]
            operation["scope"] = locator(scope.get("role", "region"), scope.get("businessAnchor") or scope.get("name", ""), scoped.get("evidenceId", ""))
            operation["target"] = locator(target.get("role", identity["role"]), target.get("businessName") or target.get("name") or identity["name"], scoped.get("evidenceId", ""))
            if scoped.get("kind") == "business-row-action" and scope.get("businessAnchor"):
                operation["scope"]["exact"] = False
                operation["scope"]["businessAnchor"] = True
            scope_anchor = _stable_scope_descendant_anchor(recording_a, recording_b, sequences, scope, target)
            if scope_anchor:
                operation["scopeAnchor"] = scope_anchor
        elif stable_semantic:
            operation["target"] = stable_semantic
            operation["crossRecordingUniqueness"] = True
            form_label_anchor = _stable_form_label_anchor(recording_a, recording_b, sequences)
            if form_label_anchor:
                form_label_anchor["evidenceId"] = stable_semantic.get("evidenceId", "")
                operation["target"] = form_label_anchor
        if (
            _has_target_reveal_scroll(recording_a, int(sequences.get("A") or 0))
            and _has_target_reveal_scroll(recording_b, int(sequences.get("B") or 0))
        ):
            operation["revealByScrolling"] = True
            operation["revealEvidence"] = "paired-non-window-scroll-before-target"
        append(operation, order)

    inputs: dict[str, dict[str, dict]] = {}
    input_support_sequences = {"A": set(), "B": set()}
    for label, recording in (("A", recording_a), ("B", recording_b)):
        for step in recording.get("steps", []):
            if (label == "A" and step.get("sequence") in consumed_a) or (label == "B" and step.get("sequence") in consumed_b):
                continue
            element = step.get("element") or {}
            if step.get("action") != "input" or element.get("role") not in {"textbox", "combobox"} or not (element.get("name") or element.get("placeholder")):
                continue
            anchor_evidence = _input_row_anchor(recording, step)
            name = anchor_evidence[0] if anchor_evidence else semantic_text(element.get("name") or element.get("placeholder"))
            if anchor_evidence:
                input_support_sequences[label].update(anchor_evidence[1])
            # Repeated input events in the same field (for example t -> test)
            # represent one final configured value. Keep the last event.
            current = inputs.setdefault(name, {})
            if label not in current or int(step.get("sequence") or 0) > int(current[label]["step"].get("sequence") or 0):
                prior_sequences = current.get(label, {}).get("inputSequences", [])
                current[label] = {
                    "label": label, "step": step,
                    "rowAnchor": anchor_evidence[0] if anchor_evidence else None,
                    "supportSequences": anchor_evidence[1] if anchor_evidence else [],
                    "inputSequences": [*prior_sequences, int(step.get("sequence"))],
                }

    for index, (name, occurrences_by_label) in enumerate(inputs.items(), 1):
        occurrences = list(occurrences_by_label.values())
        if set(occurrences_by_label) != {"A", "B"}:
            unresolved.append({"target": name, "reason": "input is not present in both recordings"})
            continue
        sample = occurrences_by_label["A"]["step"]
        paired = occurrences_by_label["B"]["step"]
        order = float(sample.get("sequence") or 1000 + index)
        element = sample.get("element") or {}
        row_anchor_stable = occurrences_by_label["A"].get("rowAnchor") == occurrences_by_label["B"].get("rowAnchor") and occurrences_by_label["A"].get("rowAnchor")
        stable_input = _paired_recording_semantic_locator(sample, paired)
        if row_anchor_stable:
            stable_input = {"by": "recorded-row-anchor", "role": element["role"], "name": row_anchor_stable, "exact": True, "crossRecordingVerified": True}
        elif (
            element.get("placeholder")
            and element.get("placeholder") == (paired.get("element") or {}).get("placeholder")
        ):
            stable_input = {"by": "placeholder", "role": element["role"], "name": element["placeholder"], "exact": True, "crossRecordingVerified": True}
        scope_chain = ((element.get("context") or {}).get("scope") or [])
        scope_item = next((item for item in reversed(scope_chain) if item.get("role") in {"fieldset", "dialog", "region", "main"}), None)
        config_key = f"input_{index}"
        collection_a = [
            {**item, "value": _collection_item_value(item)}
            for item in ((sample.get("selectedCollectionEvidence") or {}).get("after") or [])
            if _collection_item_value(item)
        ]
        collection_b = [
            {**item, "value": _collection_item_value(item)}
            for item in ((paired.get("selectedCollectionEvidence") or {}).get("after") or [])
            if _collection_item_value(item)
        ]
        if collection_a and collection_b:
            unresolved.append({
                "target": name,
                "reason": "recordings prove collection-shaped state but not append versus exact-replacement semantics",
                "question": {
                    "kind": "collection-semantics",
                    "options": ["append", "replace-exactly", "stop-on-existing"],
                },
                "candidateOperation": {
                    "operation": "set-exact-collection",
                    "configKey": config_key,
                    "observedSelectedA": [item.get("value") for item in collection_a if item.get("value")],
                    "observedSelectedB": [item.get("value") for item in collection_b if item.get("value")],
                    "evidenceStatus": "requires-business-confirmation",
                },
            })
        before = ((sample.get("observation") or {}).get("before") or {}).get("component") or {}
        related = [
            item for item in before.get("controls", [])
            # A prerequisite can only be inferred here when the recording proves
            # that it was already active before the input became usable. Merely
            # sharing a word with an unchecked sibling is not causal evidence.
            if item.get("role") in {"checkbox", "radio"}
            and item.get("checked") in {True, "true"}
            and item.get("name") and _overlap(name, item["name"])
        ]
        for related_index, control in enumerate(related, 1):
            # A main landmark's computed name is commonly the concatenation of
            # the entire page and may be recorder-truncated. Its length cannot
            # establish identity. Prefer the stable target itself and retain the
            # compiler's mandatory uniqueness check.
            reliable_scope = (
                scope_item
                and scope_item.get("role") not in {"main", "navigation"}
                and len(semantic_text(scope_item.get("name", ""))) < 120
            )
            append({
                "id": f"ensure-{config_key}", "operation": "ensure-control-state",
                **({"scope": locator(scope_item["role"], scope_item.get("name", ""))} if reliable_scope else {}),
                "target": locator(control["role"], clean_control_name(control["name"])),
                "desiredState": "checked", "risk": "reversible",
                **({"runtimeUniquenessRequired": True} if scope_item and not reliable_scope else {}),
            }, order - (0.1 / related_index))
        append({
            "id": f"fill-{config_key}", "operation": "fill-from-config",
            **({"scope": locator(scope_item["role"], scope_item.get("name", ""))} if scope_item and not stable_input else {}),
            "target": stable_input or locator(element["role"], name), "configKey": config_key, "risk": "reversible",
            **({"crossRecordingUniqueness": True} if stable_input else {}),
            "businessLabel": name,
            "recordingSequences": {
                "A": sorted({*occurrences_by_label["A"].get("inputSequences", []), *occurrences_by_label["A"].get("supportSequences", [])}),
                "B": sorted({*occurrences_by_label["B"].get("inputSequences", []), *occurrences_by_label["B"].get("supportSequences", [])}),
            },
        }, order)

    # Label/container clicks used only to reveal or focus a cross-recording
    # verified input row are represented by the fill operation itself.
    input_support_evidence_ids = set()
    for cross_step in cross.get("matchedSteps", []):
        sequences = cross_step.get("recordingSequences") or {}
        if (
            sequences.get("A") in input_support_sequences["A"]
            and sequences.get("B") in input_support_sequences["B"]
        ):
            input_support_evidence_ids.add(cross_step.get("evidenceStepId"))
    unresolved[:] = [
        item for item in unresolved
        if not (
            item.get("reason") == "click has no stable cross-recording scope"
            and item.get("evidenceStepId") in input_support_evidence_ids
        )
    ]

    existing_control_targets = {
        (item.get("target", {}).get("role"), clean_control_name(item.get("target", {}).get("name", "")))
        for item in operations if item.get("operation") == "ensure-control-state"
    }
    for index, confirmation in enumerate(control_state_confirmations or [], 1):
        role = confirmation.get("role")
        name = clean_control_name(confirmation.get("name", ""))
        desired = confirmation.get("desiredState")
        if role not in {"checkbox", "radio"} or not name or desired not in {"checked", "unchecked"}:
            unresolved.append({"reason": "invalid user-confirmed control state", "confirmation": confirmation})
            continue
        if (role, name) in existing_control_targets:
            continue

        expected = desired == "checked"
        sources = {}
        for label, recording in (("A", recording_a), ("B", recording_b)):
            matches = []
            for step in recording.get("steps", []):
                for side in ("before", "after"):
                    component = (((step.get("observation") or {}).get(side) or {}).get("component") or {})
                    for control in component.get("controls", []):
                        checked = control.get("checked") in {True, "true"}
                        if control.get("role") == role and clean_control_name(control.get("name", "")) == name and checked == expected:
                            matches.append(int(step.get("sequence") or 0))
            if matches:
                sources[label] = min(matches)
        if set(sources) != {"A", "B"}:
            unresolved.append({
                "reason": "user-confirmed control state is not supported by both recordings",
                "confirmation": confirmation, "recordingSequences": sources,
            })
            continue
        append({
            "id": f"confirmed-control-{index}", "operation": "ensure-control-state",
            "target": locator(role, name), "desiredState": desired, "risk": "reversible",
            "confirmationStatus": "user-confirmed",
            "recordingSequences": {"A": [sources["A"]], "B": [sources["B"]]},
            "runtimeUniquenessRequired": True,
        }, min(sources.values()) - (0.3 - index * 0.01))
        existing_control_targets.add((role, name))

    for supplemental in cross.get("supplementalMatches") or []:
        if supplemental.get("promotedToMatchedEvidence"):
            continue
        base_label, base_sequence = supplemental.get("baseRecording"), supplemental.get("baseSequence")
        already_generated = any(
            base_sequence in (
                (operation.get("recordingSequences") or {}).get(base_label)
                if isinstance((operation.get("recordingSequences") or {}).get(base_label), list)
                else [(operation.get("recordingSequences") or {}).get(base_label)]
            )
            for operation in operations
        )
        if already_generated:
            continue
        identity = supplemental.get("identity") or {}
        unresolved.append({
            "reason": "runtime-variant-unknown: independently repeated action has no stable executable locator",
            "identity": identity,
            "recordingSequences": {
                supplemental.get("baseRecording"): [supplemental.get("baseSequence")],
            },
            "supplementEvidence": {
                "source": supplemental.get("supplement"),
                "sequence": supplemental.get("supplementSequence"),
                "alignmentScore": supplemental.get("alignmentScore"),
            },
        })

    terminal_close = next((
        (step.get("stableEvidence") or {}).get("terminalDialogClosed")
        for step in cross.get("matchedSteps", [])
        if (step.get("stableEvidence") or {}).get("terminalDialogClosed")
    ), None)
    terminal_candidates = []
    for recording in (recording_a, recording_b):
        for step in reversed(recording.get("steps", [])):
            element = step.get("element") or {}
            if element.get("role") == "main" and element.get("name"):
                terminal_candidates.append(semantic_text(element["name"])); break
    if terminal_close:
        append({
            "id": "verify-terminal-dialog-closed", "operation": "verify-absent",
            "target": locator(terminal_close["role"], terminal_close["name"], exact=False), "risk": "read-only",
            "terminalEvidence": terminal_close,
        }, 1_000_000)
    elif len(terminal_candidates) == 2 and terminal_candidates[0] == terminal_candidates[1]:
        append({"id": "verify-terminal", "operation": "verify-stage", "target": locator("main", terminal_candidates[0]), "risk": "read-only"}, 1_000_000)
    else:
        unresolved.append({"reason": "recordings do not prove one identical terminal main region"})

    operations.sort(key=lambda item: item.pop("_order"))
    result = {"version": 1, "operations": operations, "unresolved": unresolved, "rejectedHypotheses": rejected_hypotheses}
    validate_ir(result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("recording_a", type=Path); parser.add_argument("recording_b", type=Path)
    parser.add_argument("cross_evidence", type=Path); parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    result = derive_ir(*[json.loads(path.read_text(encoding="utf-8")) for path in (args.recording_a, args.recording_b, args.cross_evidence)])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"operations={len(result['operations'])}, unresolved={len(result['unresolved'])}, output={args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
