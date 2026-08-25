"""Extract actual Playwright locator chains and compare them with recording evidence."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class LocatorPart:
    kind: str
    role: str | None = None
    name: str | None = None
    value: str | None = None


@dataclass(frozen=True)
class ActualLocator:
    path: Path
    line: int
    function: str
    parts: tuple[LocatorPart, ...]

    @property
    def target(self) -> LocatorPart | None:
        return self.parts[-1] if self.parts else None

    @property
    def scopes(self) -> tuple[LocatorPart, ...]:
        return self.parts[:-1]


def literal(node: ast.AST | None, bindings: dict[str, Any] | None = None) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and bindings and node.id in bindings:
        return bindings[node.id]
    return None


def _part_from_call(call: ast.Call, bindings: dict[str, Any]) -> LocatorPart | None:
    if not isinstance(call.func, ast.Attribute):
        return None
    method = call.func.attr
    if method == "get_by_role":
        role = literal(call.args[0], bindings) if call.args else None
        name_node = next((item.value for item in call.keywords if item.arg == "name"), None)
        return LocatorPart("role", str(role) if role is not None else None, str(literal(name_node, bindings)) if literal(name_node, bindings) is not None else None)
    if method == "get_by_text":
        value = literal(call.args[0], bindings) if call.args else None
        return LocatorPart("text", name=str(value) if value is not None else None)
    if method == "locator":
        value = literal(call.args[0], bindings) if call.args else None
        return LocatorPart("css", value=str(value) if value is not None else None)
    if method == "filter":
        value_node = next((item.value for item in call.keywords if item.arg == "has_text"), None)
        value = literal(value_node, bindings)
        return LocatorPart("filter", name=str(value) if value is not None else None)
    return None


def _chain(node: ast.AST, env: dict[str, tuple[LocatorPart, ...]], bindings: dict[str, Any]) -> tuple[LocatorPart, ...] | None:
    if isinstance(node, ast.Await):
        return _chain(node.value, env, bindings)
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in {"page", "owner", "scope"}:
            return ()
        return None
    if isinstance(node, ast.Attribute) and node.attr == "page":
        return ()
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args:
        base = _chain(node.args[0], env, bindings)
        if isinstance(node.args[0], ast.Name) and node.args[0].id != "page" and base is not None:
            base = base + (LocatorPart("variable-scope", value=node.args[0].id),)
        if len(node.args) >= 3:
            role, name = literal(node.args[1], bindings), literal(node.args[2], bindings)
            if base is not None and isinstance(role, str) and isinstance(name, str):
                return base + (LocatorPart("role", role, name),)
        # Common locator guard helpers return their first locator argument.
        return base
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return None
    base = _chain(node.func.value, env, bindings)
    part = _part_from_call(node, bindings)
    if base is None or part is None:
        return None
    return base + (part,)


def extract_actual_locators(root: Path) -> list[ActualLocator]:
    results: list[ActualLocator] = []
    for path in root.rglob("*.py"):
        if "tests" in path.parts or "__pycache__" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for function in (node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
            env: dict[str, tuple[LocatorPart, ...]] = {"page": ()}
            bindings: dict[str, Any] = {}
            for node in ast.walk(function):
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    chain = _chain(node.value, env, bindings)
                    if chain is not None:
                        env[node.targets[0].id] = chain
                    value = literal(node.value, bindings)
                    if value is not None:
                        bindings[node.targets[0].id] = value
                if not isinstance(node, ast.Call):
                    continue
                chain = _chain(node, env, bindings)
                if chain:
                    results.append(ActualLocator(path, node.lineno, function.name, chain))
    return list(dict.fromkeys(results))


def expected_scoped_targets(cross_data: dict) -> list[dict]:
    expected = []
    seen = set()
    for step in cross_data.get("matchedSteps", []):
        accepted = (step.get("stableEvidence") or {}).get("acceptedLocators", [])
        independent_semantics = {
            (match.group(1), match.group(2))
            for locator in accepted
            if locator.get("type") == "semantic"
            and locator.get("verifiedAtRecording")
            and locator.get("matchCount") == 1
            and locator.get("matchedRecordedTarget")
            and (match := re.fullmatch(r'role=([^;]+);\s*name="(.*)"', locator.get("value", "")))
        }
        for locator in accepted:
            scope, target = locator.get("scope") or {}, locator.get("target") or {}
            if scope and target:
                target_identity = (target.get("role"), target.get("businessName") or target.get("name") or target.get("rawName"))
                # Do not require a recorded container when the same evidence
                # proves that the target itself is independently unique.
                if target_identity in independent_semantics and locator.get("kind") != "business-row-action":
                    continue
                item = {
                    "evidenceStepId": step.get("evidenceStepId"),
                    "recordingSequences": step.get("recordingSequences") or {},
                    "evidenceId": locator.get("evidenceId"),
                    "targetRole": target.get("role"),
                    "targetName": target.get("businessName") or target.get("name") or target.get("rawName"),
                    "scopeRole": "row" if scope.get("role") == "tr" else scope.get("role"),
                    "scopeName": scope.get("businessAnchor") or scope.get("name"),
                }
                key = (item["evidenceStepId"], item["targetRole"], item["targetName"], item["scopeRole"], item["scopeName"])
                if key not in seen:
                    seen.add(key)
                    expected.append(item)
    return expected


def missing_scope_matches(actual: list[ActualLocator], cross_data: dict, trace_data: dict | None = None) -> list[tuple[ActualLocator, dict]]:
    failures = []
    seen = set()
    for expected in expected_scoped_targets(cross_data):
        sequences = {int(value) for value in expected.get("recordingSequences", {}).values() if value is not None}
        allowed_functions = {
            str(item.get("function", "")).rsplit(".", 1)[-1]
            for item in (trace_data or {}).get("sequenceMap", [])
            if sequences & {int(value) for value in item.get("sequences", [])}
        }
        for locator in actual:
            target = locator.target
            if not target or target.kind != "role":
                continue
            if target.role != expected["targetRole"] or target.name != expected["targetName"]:
                continue
            if allowed_functions and locator.function not in allowed_functions:
                continue
            scope_role = expected["scopeRole"]
            has_role_scope = any(part.kind == "role" and part.role == scope_role for part in locator.scopes)
            has_text_scope = any(part.kind == "filter" and part.name for part in locator.scopes)
            has_named_scope = any(part.kind == "variable-scope" for part in locator.scopes)
            if not has_role_scope and not has_text_scope and not has_named_scope:
                key = (locator.path, locator.line, locator.function, expected["targetRole"], expected["targetName"], expected["scopeRole"])
                if key not in seen:
                    seen.add(key)
                    failures.append((locator, expected))
    return failures
