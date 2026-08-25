"""Static safety gate for AI-generated Playwright business workflow packages."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from locator_evidence_analyzer import extract_actual_locators, missing_scope_matches


@dataclass(frozen=True)
class Finding:
    severity: str
    path: Path
    line: int
    message: str


def line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def scan_file(path: Path) -> list[Finding]:
    text = path.read_text(encoding="utf-8")
    findings: list[Finding] = []

    def add(pattern: str, severity: str, message: str, flags: int = 0) -> None:
        for match in re.finditer(pattern, text, flags):
            findings.append(Finding(severity, path, line_number(text, match.start()), message))

    add(r'name\s*=\s*r?["\']/\^.*?/["\']', "ERROR",
        "Playwright name received a JavaScript-style regex string; use re.compile(...).")
    add(r'get_by_role\([^\n]*name\s*=\s*["\'](?:搜索|创建|下一步|移除|保存|提交|发布)["\'](?![^\n]*exact\s*=)',
        "WARNING", "Critical short accessible name is not exact and may match multiple controls.")
    add(r'get_by_role\(["\']button["\']\s*,\s*name\s*=\s*["\']查看目标选项["\']',
        "WARNING", "Repeated action must be scoped to the associated business row/group.")
    add(r'if\s+await\s+\w+\.count\(\)\s*==\s*0\s*:\s*\n\s*return\s+True', "ERROR",
        "Absence of a locator is treated as proof of business success; return unknown unless authoritative state proves it.")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        tree = None
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)] if tree else []
    waiter_names = {
        function.name for function in functions
        if any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "wait_for" for call in ast.walk(function))
    }
    changed = True
    while changed:
        changed = False
        for function in functions:
            if function.name not in waiter_names and any(
                isinstance(call, ast.Call) and (
                    (isinstance(call.func, ast.Name) and call.func.id in waiter_names)
                    or (isinstance(call.func, ast.Attribute) and call.func.attr in waiter_names)
                )
                for call in ast.walk(function)
            ):
                waiter_names.add(function.name); changed = True
    for function in functions:
        calls = [call for call in ast.walk(function) if isinstance(call, ast.Call)]
        counts = [call for call in calls if isinstance(call.func, ast.Attribute) and call.func.attr == "count"]
        waits = [
            call for call in calls
            if (isinstance(call.func, ast.Attribute) and call.func.attr == "wait_for")
            or (isinstance(call.func, ast.Name) and call.func.id in waiter_names)
            or (isinstance(call.func, ast.Attribute) and call.func.attr in waiter_names)
        ]
        if counts and (not waits or min((call.lineno, call.col_offset) for call in counts) < min((call.lineno, call.col_offset) for call in waits)):
            first = min(counts, key=lambda call: (call.lineno, call.col_offset))
            findings.append(Finding("ERROR", path, first.lineno,
                                    "Locator count is checked before the function's first wait. Wait for appearance/actionability, then enforce uniqueness."))
    add(r'get_attribute\(\s*["\']data-[^"\']+["\']\s*\)', "ERROR",
        "A data-* business-state reader requires recording/runtime evidence; do not invent page attributes in the executable path.")
    add(r'(?:\.fill|_fill)\(\s*(?:[ruUfFbB]*["\'][^"\']+["\']\s*\)|[^,\n]+,\s*[ruUfFbB]*["\'][^"\']+["\'])', "ERROR",
        "A literal is typed into the webpage. User-adjustable typed business input must come from config/task data.")
    add(r'if\s+await\s+[^\n]+\.count\(\)\s*:', "WARNING",
        "Element count is used as visible/open state; hidden DOM nodes still count. Check visibility or the owning control state.")
    add(r'(?:create|save|submit|publish)[^\n]*\([^\n]*\)', "INFO",
        "Review that this side-effect call is preceded by a runtime checkpoint and an identity/precondition check.", re.IGNORECASE)
    return findings


ALLOWED_CHECKPOINT_RISKS = {
    "side-effect", "creates_draft", "high", "high-risk", "manual_review", "manual-review",
}


def _typed_parameter_positions(component_paths: list[Path]) -> dict[str, set[int]]:
    definitions: dict[str, tuple[list[str], ast.AST]] = {}
    positions: dict[str, set[int]] = {}
    for path in component_paths:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                params = [arg.arg for arg in node.args.args]
                definitions[node.name] = (params, node)
                for call in (item for item in ast.walk(node) if isinstance(item, ast.Call)):
                    if isinstance(call.func, ast.Attribute) and call.func.attr in {"fill", "type", "press_sequentially"} and call.args:
                        if isinstance(call.args[0], ast.Name) and call.args[0].id in params:
                            positions.setdefault(node.name, set()).add(params.index(call.args[0].id))
    changed = True
    while changed:
        changed = False
        for caller, (params, node) in definitions.items():
            for call in (item for item in ast.walk(node) if isinstance(item, ast.Call)):
                callee = call.func.id if isinstance(call.func, ast.Name) else call.func.attr if isinstance(call.func, ast.Attribute) else None
                for index in positions.get(callee, set()):
                    if index < len(call.args) and isinstance(call.args[index], ast.Name) and call.args[index].id in params:
                        before = len(positions.get(caller, set()))
                        positions.setdefault(caller, set()).add(params.index(call.args[index].id))
                        changed |= len(positions[caller]) != before
    return positions


def _literal_calls_to_typed_functions(flow: Path, flow_text: str, typed_positions: dict[str, set[int]]) -> list[Finding]:
    findings: list[Finding] = []
    try:
        tree = ast.parse(flow_text)
    except SyntaxError:
        return findings
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else None
        if name not in typed_positions:
            continue
        literal = next((node.args[index] for index in typed_positions[name] if index < len(node.args) and isinstance(node.args[index], ast.Constant) and isinstance(node.args[index].value, str)), None)
        if literal:
            findings.append(Finding(
                "ERROR", flow, literal.lineno,
                f"{name} ultimately types into the webpage but is called with literal business value {literal.value!r}; pass config/task data.",
            ))
    return findings


def _transitive_typed_functions(component_paths: list[Path]) -> set[str]:
    """Return component functions that directly or indirectly feed a page fill."""
    calls: dict[str, set[str]] = {}
    typed: set[str] = set()
    for path in component_paths:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            called: set[str] = set()
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                name = child.func.id if isinstance(child.func, ast.Name) else child.func.attr if isinstance(child.func, ast.Attribute) else None
                if name:
                    called.add(name)
                if name in {"fill", "type", "press_sequentially"}:
                    typed.add(node.name)
            calls[node.name] = called
    changed = True
    while changed:
        changed = False
        for caller, callees in calls.items():
            if caller not in typed and callees & typed:
                typed.add(caller)
                changed = True
    return typed


def _cross_recording_findings(root: Path, cross_evidence: Path, code: str) -> list[Finding]:
    findings: list[Finding] = []
    try:
        data = json.loads(cross_evidence.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [Finding("ERROR", cross_evidence, 1, f"Invalid cross-recording evidence: {exc}")]

    if not data.get("matchedSteps"):
        return [Finding("ERROR", cross_evidence, 1, "Cross-recording evidence has no matchedSteps and cannot constrain generation.")]

    executable_strings: set[str] = set()
    for path in root.rglob("*.py"):
        if "tests" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            executable_strings.update(
                node.value for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            )
        except SyntaxError:
            pass

    for step in data.get("matchedSteps", []):
        guidance = step.get("generationGuidance", {})
        if guidance and not guidance.get("preferCrossRecordingLocators", False):
            continue
        locators = step.get("stableEvidence", {}).get("acceptedLocators", [])
        preferred_name = step.get("identity", {}).get("name")
        business_names: set[str] = set()
        for locator in locators:
            target = locator.get("target", {}) if isinstance(locator, dict) else {}
            if not isinstance(target, dict):
                target = {}
            business_name = target.get("businessName")
            raw_name = target.get("rawName")
            if business_name:
                business_names.add(str(business_name))
            if business_name and raw_name and business_name != raw_name and str(raw_name) in code:
                findings.append(Finding(
                    "ERROR", root, 1,
                    f"Executable uses icon/decorated raw name {raw_name!r} although cross-recording evidence supplies businessName {business_name!r}.",
                ))
            scope = locator.get("scope", {})
            if isinstance(scope, dict):
                anchor, raw_scope = scope.get("businessAnchor"), scope.get("name")
                if anchor and raw_scope and anchor != raw_scope and str(raw_scope) in code:
                    findings.append(Finding(
                        "ERROR", root, 1,
                        f"Executable uses the full unstable row name {raw_scope!r}; use the cross-recording business anchor {anchor!r} as scope.",
                    ))
            value = locator.get("value") if isinstance(locator, dict) else None
            raw_match = re.search(r'name=["\'](.+?)["\']', str(value or ""))
            raw_is_used = raw_match and (raw_match.group(1) in code or raw_match.group(1) in executable_strings)
            if isinstance(preferred_name, str) and raw_match and raw_match.group(1) != preferred_name and raw_is_used:
                findings.append(Finding(
                    "ERROR", root, 1,
                    f"Executable uses decorated full name {raw_match.group(1)!r}; cross-recording preferred business identity is {preferred_name!r}.",
                ))
        for business_name in business_names:
            for match in re.finditer(re.escape(business_name), code):
                window = code[max(0, match.start() - 400):match.end() + 400]
                if "nth-of-type" in window:
                    findings.append(Finding(
                        "ERROR", root, 1,
                        f"Positional nth-of-type locator is used near stable cross-recording business identity {business_name!r}.",
                    ))
                    break
    return findings


def _function_blocks(text: str) -> list[tuple[str, str, int]]:
    return [
        (match.group(1), match.group(0), match.start())
        for match in re.finditer(
            r"(?ms)^\s*(?:async\s+)?def\s+(\w+)\([^)]*\).*?(?=^\s*(?:async\s+)?def\s+|\Z)", text
        )
    ]


def _behavior_contract_findings(root: Path, flow_text: str, component_text: str, test_text: str) -> list[Finding]:
    findings: list[Finding] = []
    for name, body, offset in _function_blocks(component_text):
        if name.startswith("read_") and re.search(r"(?:set\s*\(\s*\)|:\s*set\[)", body):
            if re.search(r"wait_for\s*\([^)]*state\s*=\s*[\"']visible[\"'][^)]*\).*?count\s*\(", body, re.DOTALL):
                findings.append(Finding(
                    "ERROR", root / "components", line_number(component_text, offset),
                    f"Collection reader {name} waits for a particular selected item to become visible before testing absence; wait for the owning collection to become authoritative, then enumerate its actual items.",
                ))
            if re.search(r"\.add\s*\(\s*[\"'][^\"']+[\"']\s*\)", body):
                findings.append(Finding(
                    "ERROR", root / "components", line_number(component_text, offset),
                    f"Collection reader {name} adds a hard-coded business value and therefore cannot discover unexpected selected values required by exact-set verification.",
                ))
            if re.search(r"for\s+\w+\s+in\s*\([^)]*[\"'][^\"']+[\"'][^)]*\)", body):
                findings.append(Finding(
                    "ERROR", root / "components", line_number(component_text, offset),
                    f"Collection reader {name} enumerates a fixed list of expected values instead of reading the complete actual collection.",
                ))
        if "terminal" in name.lower():
            proof_tokens = ("read_", "verify", "assert", "expect", "page.url", "wait_for_url")
            if not any(token in body for token in proof_tokens):
                findings.append(Finding(
                    "ERROR", root / "components", line_number(component_text, offset),
                    f"Terminal function {name} performs navigation without authoritative terminal-state verification.",
                ))
    for name, body, offset in _function_blocks(test_text):
        if re.search(r"read_text\s*\(", body) and re.search(r"(?:assert(?:In|NotIn|Regex)\s*\(|\bassert\s+.+\s+(?:in|not\s+in)\s+)", body):
            findings.append(Finding(
                "ERROR", root / "tests", line_number(test_text, offset),
                f"Behavior test {name} only inspects source text; exercise the adapter with stateful locators and assert observable behavior.",
            ))
    checkpoint = re.search(r"control\.checkpoint\s*\(", flow_text)
    if checkpoint:
        before = flow_text[:checkpoint.start()]
        if not re.search(r"await\s+[^\n]*(?:verify|validate|ensure|read)[_A-Za-z0-9]*\s*\(", before, re.IGNORECASE):
            findings.append(Finding(
                "ERROR", root / "flow.py", line_number(flow_text, checkpoint.start()),
                "Runtime checkpoint occurs before an explicit read-only identity/precondition verification.",
            ))
    return findings


def _conditional_dependency_findings(root: Path, capture_data: dict, code: str) -> list[Finding]:
    findings: list[Finding] = []

    def clean_name(value: str) -> str:
        return re.sub(r"^(?:check_box(?:_outline_blank)?|radio_button_(?:checked|unchecked))\s+", "", value or "").strip()

    def shares_business_token(left: str, right: str) -> bool:
        left, right = clean_name(left), clean_name(right)
        return any(left[i:j] in right for i in range(len(left)) for j in range(i + 2, len(left) + 1))

    for step in capture_data.get("steps", []):
        transitions = step.get("controlTransitions") or []
        element = step.get("element") or {}
        target_name = element.get("name")
        before_component = ((step.get("observation") or {}).get("before") or {}).get("component") or {}
        conditional_names = {item.get("name") for item in before_component.get("conditionalFields", []) if item.get("name")}
        if step.get("action") == "input" and target_name in conditional_names and target_name in code:
            prerequisites = [
                item.get("name") for item in before_component.get("controls", [])
                if item.get("role") in {"checkbox", "radio"}
                and str(item.get("checked")).lower() == "true"
                and item.get("name") and shares_business_token(target_name, item.get("name"))
            ]
            for prerequisite in prerequisites:
                if prerequisite not in code and clean_name(prerequisite) not in code:
                    findings.append(Finding(
                        "ERROR", root, 1,
                        f"Conditional input {target_name!r} is used without ensuring the related recorded selected control {clean_name(prerequisite)!r}.",
                    ))
    return findings


def _mechanical_conditional_click_findings(root: Path, captures: list[dict]) -> list[Finding]:
    control_names: set[str] = set()
    for data in captures:
        for step in data.get("steps", []):
            transitions = step.get("controlTransitions") or []
            observations = [((step.get("observation") or {}).get(side) or {}).get("component") or {} for side in ("before", "after")]
            controls = [(item.get("control") or {}) for item in transitions]
            controls += [item for observation in observations for item in observation.get("controls", [])]
            for control in controls:
                if control.get("role") in {"checkbox", "radio"} and control.get("name"):
                    control_names.add(re.sub(r"^(?:check_box(?:_outline_blank)?|radio_button_(?:checked|unchecked))\s+", "", control["name"]).strip())
    findings: list[Finding] = []
    for path in (root / "components").rglob("*.py") if (root / "components").is_dir() else []:
        text = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for function in (node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
            assignments: dict[str, tuple[str, int]] = {}
            for node in ast.walk(function):
                if not isinstance(node, ast.Assign) or len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
                    continue
                call = node.value
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "get_by_text" and call.args:
                    value = call.args[0].value if isinstance(call.args[0], ast.Constant) else None
                    if isinstance(value, str) and value in control_names:
                        assignments[node.targets[0].id] = (value, node.lineno)
            body = ast.get_source_segment(text, function) or ""
            for variable, (value, line) in assignments.items():
                if re.search(rf"await\s+{re.escape(variable)}\.count\(\).*?await\s+{re.escape(variable)}\.click\(", body, re.DOTALL):
                    if not re.search(r"is_checked\(|aria-checked|get_attribute\(\s*[\"']checked", body):
                        findings.append(Finding(
                            "ERROR", path, line,
                            f"Conditional {value!r} is clicked based only on presence; read its selected state and ensure the target state instead of toggling mechanically.",
                        ))
    return findings


def validate(root: Path, capture: Path | list[Path] | None = None, cross_evidence: Path | None = None) -> list[Finding]:
    findings: list[Finding] = []
    flow = root / "flow.py"
    if not flow.is_file():
        return [Finding("ERROR", root, 1, "Missing required flow.py")]
    for path in root.rglob("*.py"):
        if any(part in {"__pycache__", ".venv", "venv"} for part in path.parts):
            continue
        findings.extend(scan_file(path))
    flow_text = flow.read_text(encoding="utf-8")
    root_name = root.name.replace("-", "_")
    for path in (root / "tests").rglob("*.py") if (root / "tests").is_dir() else []:
        text = path.read_text(encoding="utf-8")
        match = re.search(rf'^\s*(?:from|import)\s+{re.escape(root_name)}\b', text, re.MULTILINE)
        if match:
            findings.append(Finding("ERROR", path, line_number(text, match.start()),
                                    "Tests import the package by its directory name and will not run from the package root. Use root-local imports or prove the documented parent-directory command."))
    first_side_effect = re.search(r"\b(?:create|save|submit|publish)\w*\s*\(", flow_text, re.IGNORECASE)
    first_checkpoint = re.search(r"control\.checkpoint\s*\(", flow_text)
    if first_side_effect and (not first_checkpoint or first_checkpoint.start() > first_side_effect.start()):
        findings.append(Finding("ERROR", flow, line_number(flow_text, first_side_effect.start()),
                                "First create/save/submit/publish action occurs before a runtime checkpoint."))
    component_paths = list((root / "components").rglob("*.py")) if (root / "components").is_dir() else []
    component_text = "\n".join(path.read_text(encoding="utf-8") for path in component_paths)
    test_text = "\n".join(path.read_text(encoding="utf-8") for path in (root / "tests").rglob("*.py")) if (root / "tests").is_dir() else ""
    findings.extend(_behavior_contract_findings(root, flow_text, component_text, test_text))
    if any(token in component_text for token in ("get_by_role(", ".locator(", "get_by_text(")):
        fixture_markers = ("set_content(", "page.set_content", "LocatorFake", "FakeLocator", "class Locator", "locator_fixture", "DOM_FIXTURE")
        if not any(marker in test_text for marker in fixture_markers):
            findings.append(Finding("ERROR", root / "tests", 1,
                                    "Playwright locator adapter has no DOM/locator fixture test; FakeUI/state-machine tests are insufficient."))
    captures = [capture] if isinstance(capture, Path) else list(capture or [])
    capture_data = [json.loads(path.read_text(encoding="utf-8")) for path in captures if path.is_file()]
    findings.extend(_mechanical_conditional_click_findings(root, capture_data))
    for recorded in capture_data:
        findings.extend(_conditional_dependency_findings(root, recorded, flow_text + "\n" + component_text))
    if capture_data:
        data = capture_data[0]
        transition_sequences = {int(step["sequence"]) for step in data.get("steps", []) if step.get("controlTransitions")}
        collection_sequences = {int(step["sequence"]) for step in data.get("steps", []) if step.get("selectedCollectionEvidence")}
        trace_path = root / "traceability.json"
        if not trace_path.is_file():
            findings.append(Finding("ERROR", root, 1,
                                    "Missing traceability.json; prose ranges cannot prove that every recorded business action is preserved in code order."))
        else:
            try:
                trace = json.loads(trace_path.read_text(encoding="utf-8"))
                mappings = trace.get("sequenceMap", [])
                if not isinstance(mappings, list) or not mappings:
                    raise ValueError("sequenceMap must be a non-empty array")
                for index, item in enumerate(mappings):
                    required_keys = {"sequences", "disposition", "function", "action"}
                    missing_keys = required_keys - set(item)
                    if missing_keys:
                        findings.append(Finding("ERROR", trace_path, 1,
                                                f"sequenceMap[{index}] is missing required keys: {sorted(missing_keys)}"))
                    if item.get("disposition") not in {"executed", "omitted"}:
                        findings.append(Finding("ERROR", trace_path, 1,
                                                f"sequenceMap[{index}].disposition must be executed or omitted"))
                    if not isinstance(item.get("sequences"), list) or not item.get("sequences"):
                        findings.append(Finding("ERROR", trace_path, 1,
                                                f"sequenceMap[{index}].sequences must be a non-empty integer array"))
                mapped = {int(seq) for item in mappings for seq in item.get("sequences", [])}
                required = {int(step["sequence"]) for step in data.get("steps", []) if step.get("action") not in {"scroll", "business"}}
                missing = sorted(required - mapped)
                if missing:
                    findings.append(Finding("ERROR", trace_path, 1,
                                            f"Recorded business sequences are not mapped to code or an explicit disposition: {missing}"))
                order = [int(seq) for item in mappings for seq in item.get("sequences", []) if item.get("disposition") == "executed"]
                if order != sorted(order):
                    findings.append(Finding("ERROR", trace_path, 1,
                                            "Executed sequenceMap entries are out of recording order; cross-stage reordering requires an explicit verified rule."))
                for item in mappings:
                    if item.get("disposition") == "omitted" and not item.get("reason"):
                        findings.append(Finding("ERROR", trace_path, 1, "Every omitted recorded action requires a reason."))
                evidence = trace.get("evidenceConsumption")
                if not isinstance(evidence, dict):
                    findings.append(Finding("ERROR", trace_path, 1,
                                            "traceability.json must contain evidenceConsumption."))
                else:
                    for key in ("controlTransitions", "selectedCollectionEvidence"):
                        records = evidence.get(key)
                        if not isinstance(records, list) or not records:
                            findings.append(Finding("ERROR", trace_path, 1,
                                                    f"evidenceConsumption.{key} must document consumed or intentionally ignored evidence."))
                    expected_by_key = {
                        "controlTransitions": transition_sequences,
                        "selectedCollectionEvidence": collection_sequences,
                    }
                    for key, expected_sequences in expected_by_key.items():
                        records = evidence.get(key, []) if isinstance(evidence.get(key), list) else []
                        documented = {
                            int(seq) for record in records if isinstance(record, dict)
                            for seq in record.get("sequences", [])
                        }
                        missing_evidence = sorted(expected_sequences - documented)
                        if missing_evidence:
                            findings.append(Finding("ERROR", trace_path, 1,
                                                    f"evidenceConsumption.{key} does not consume or explicitly ignore capture sequences: {missing_evidence}"))
                    for key in ("controlTransitions", "selectedCollectionEvidence"):
                        for record in evidence.get(key, []) if isinstance(evidence.get(key), list) else []:
                            sequences = record.get("sequences", []) if isinstance(record, dict) else []
                            consumer = str(record.get("consumer", "")) if isinstance(record, dict) else ""
                            if len(sequences) > 8 and (" and " in consumer.lower() or "," in consumer):
                                findings.append(Finding(
                                    "ERROR", trace_path, 1,
                                    f"evidenceConsumption.{key} uses one blanket claim for {len(sequences)} sequences and multiple consumers; split it into specific evidence-to-function mappings.",
                                ))
                rules = trace.get("businessRules")
                if not isinstance(rules, list) or not rules:
                    findings.append(Finding("ERROR", trace_path, 1,
                                            "traceability.json must preserve recording/user-confirmed businessRules."))
                else:
                    for index, rule in enumerate(rules):
                        for key in ("id", "rule", "source", "implementation", "tests"):
                            if not rule.get(key):
                                findings.append(Finding("ERROR", trace_path, 1,
                                                        f"businessRules[{index}] is missing {key}."))
                        if rule.get("source") not in {"recording", "user-confirmed"}:
                            findings.append(Finding("ERROR", trace_path, 1,
                                                    f"businessRules[{index}].source must be recording or user-confirmed."))
                        for test_name in rule.get("tests", []):
                            leaf = str(test_name).rsplit(".", 1)[-1]
                            if leaf and leaf not in test_text:
                                findings.append(Finding("ERROR", root / "tests", 1,
                                                        f"Business rule {rule.get('id', index)!r} cites missing test {test_name!r}."))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                findings.append(Finding("ERROR", trace_path, 1, f"Invalid traceability.json: {exc}"))
    docs = "\n".join(path.read_text(encoding="utf-8", errors="ignore") for path in root.glob("*.md"))
    code = flow_text + "\n" + component_text
    if re.search(r"严格(?:相等|替换)|exact(?:ly|[- ]match|[- ]replacement)", docs, re.IGNORECASE):
        match = re.search(r"\.issubset\s*\(", code)
        if match:
            findings.append(Finding("ERROR", flow, 1,
                                    "Exact-set business rule is implemented with issubset(); require actual == target and add/remove deltas."))
    reader_names = re.findall(r"async\s+def\s+(read_[A-Za-z0-9_]+)\s*\(", component_text)
    for reader in reader_names:
        if not re.search(rf"\b{re.escape(reader)}\s*\(", test_text):
            findings.append(Finding("ERROR", root / "tests", 1,
                                    f"Page-state reader {reader} has no direct adapter fixture test."))
    if re.search(r"unactionable|not[_ -]?enabled|temporar(?:y|ily)[_ -]?(?:disabled|unactionable)", test_text, re.IGNORECASE):
        if not re.search(r"trial\s*=\s*True|to_be_enabled|state\s*=\s*[\"']enabled", code):
            findings.append(Finding("ERROR", root / "tests", 1,
                                    "Tests claim temporarily-unactionable coverage, but production code has no enabled/actionability wait."))
    typed_functions = set()
    for match in re.finditer(r"(?ms)^\s*(?:async\s+)?def\s+(\w+)\([^)]*\).*?(?=^\s*(?:async\s+)?def\s+|\Z)", component_text):
        if re.search(r"(?:\.fill|_fill)\(", match.group(0)):
            typed_functions.add(match.group(1))
    typed_functions.update(_transitive_typed_functions(component_paths))
    typed_positions = _typed_parameter_positions(component_paths)
    for function_name in typed_functions:
        literal_call = re.search(
            rf"\b{re.escape(function_name)}\s*\([^\n)]*\{{\s*[ruUfFbB]*[\"'][^\"']+[\"']\s*\}}",
            flow_text,
        )
        if literal_call:
            findings.append(Finding("ERROR", flow, line_number(flow_text, literal_call.start()),
                                    f"{function_name} ultimately types into the webpage but is called with a literal business value; pass config/task data."))
    findings.extend(_literal_calls_to_typed_functions(flow, flow_text, typed_positions))
    schema_path = root / "config.schema.json"
    if schema_path.is_file():
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            flow_tree = ast.parse(flow_text)
            typed_config_keys: set[str] = set()
            for node in ast.walk(flow_tree):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else None
                if name not in typed_functions:
                    continue
                for arg in node.args:
                    if isinstance(arg, ast.Subscript) and isinstance(arg.value, ast.Name) and arg.value.id == "config":
                        key = arg.slice.value if isinstance(arg.slice, ast.Constant) else None
                        if isinstance(key, str):
                            typed_config_keys.add(key)
            for key in sorted(typed_config_keys):
                definition = (schema.get("properties") or {}).get(key)
                if isinstance(definition, dict) and "const" in definition:
                    findings.append(Finding(
                        "ERROR", schema_path, 1,
                        f"Config field {key!r} ultimately types into the webpage but is locked by const; keep user-adjustable typed inputs configurable.",
                    ))
        except (json.JSONDecodeError, SyntaxError):
            pass

    code = flow_text + "\n" + component_text
    for match in re.finditer(r"control\.checkpoint\s*\([^)]*?risk\s*=\s*[\"']([^\"']+)[\"']", code, re.DOTALL):
        if match.group(1) not in ALLOWED_CHECKPOINT_RISKS:
            findings.append(Finding(
                "ERROR", flow, line_number(flow_text, min(match.start(), len(flow_text))),
                f"Unsupported runtime checkpoint risk {match.group(1)!r}; use one of {sorted(ALLOWED_CHECKPOINT_RISKS)}.",
            ))
    for match in re.finditer(r"(?s)for\s+\w+\s+in\s+[^:]+:\s*.{0,500}?\.nth\(\s*0\s*\)\.click\s*\(", code):
        findings.append(Finding(
            "ERROR", root, line_number(code, match.start()),
            "A collection-difference loop always clicks nth(0); locate the control by the current business value and verify that value was removed.",
        ))
    for match in re.finditer(r"evidenced\s+by\s+(?:the\s+)?(?:other|language|location|another)\s+(?:collection|component)", code, re.IGNORECASE):
        findings.append(Finding(
            "ERROR", root, line_number(code, match.start()),
            "Executable locator is justified by evidence from a different component; cross-component selector extrapolation is not recording evidence.",
        ))
    if cross_evidence:
        if not cross_evidence.is_file():
            findings.append(Finding("ERROR", cross_evidence, 1, "Cross-recording evidence file does not exist."))
        else:
            findings.extend(_cross_recording_findings(root, cross_evidence, code))
            cross_data = json.loads(cross_evidence.read_text(encoding="utf-8"))
            actual_locators = extract_actual_locators(root)
            trace_data = json.loads((root / "traceability.json").read_text(encoding="utf-8")) if (root / "traceability.json").is_file() else None
            for locator, expected in missing_scope_matches(actual_locators, cross_data, trace_data):
                findings.append(Finding(
                    "ERROR", locator.path, locator.line,
                    f"Actual locator for {expected['targetRole']} {expected['targetName']!r} drops recorded {expected['scopeRole']!r} scope ({expected['evidenceId']}).",
                ))
    unique = list(dict.fromkeys(findings))
    return sorted(unique, key=lambda item: (item.severity != "ERROR", str(item.path), item.line))


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate an AI-generated business workflow candidate")
    parser.add_argument("package", type=Path)
    parser.add_argument("--capture", type=Path, action="append", help="Business-workflow capture JSON; repeat for each recording")
    parser.add_argument("--cross-evidence", type=Path, help="Optional merged same-condition recording evidence JSON")
    parser.add_argument("--report", type=Path, help="Write a concise Markdown repair report for an external AI")
    args = parser.parse_args()
    root = args.package.resolve()
    findings = validate(
        root,
        [path.resolve() for path in args.capture] if args.capture else None,
        args.cross_evidence.resolve() if args.cross_evidence else None,
    )
    for item in findings:
        print(f"{item.severity}: {item.path}:{item.line}: {item.message}")
    errors = sum(item.severity == "ERROR" for item in findings)
    print(f"Checked {root}: {errors} error(s), {len(findings) - errors} advisory finding(s)")
    if args.report:
        report = [
            "# Candidate validation repair report",
            "",
            "Failure-repair mode: modify this candidate package locally; do not regenerate or rewrite the workflow.",
            "",
            f"Validation result: {errors} error(s), {len(findings) - errors} advisory finding(s).",
            "",
            "## Findings",
            "",
        ]
        report.extend(
            f"- **{item.severity}** `{item.path.relative_to(root) if item.path.is_relative_to(root) else item.path}`:{item.line} — {item.message}"
            for item in findings
        )
        report.extend([
            "", "## Required completion", "",
            "Run package tests and the formal validator again. Fix every ERROR. Preserve verified working functions and leave only recording-unproved runtime variants for browser diagnostics.",
        ])
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text("\n".join(report) + "\n", encoding="utf-8")
        print(f"Repair report: {args.report.resolve()}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
