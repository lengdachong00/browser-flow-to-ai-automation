from __future__ import annotations

import ast
import unittest

from workflow_ir_compiler import compile_ir, validate_ir


def locator(role, name):
    return {"role": role, "name": name, "exact": True, "evidenceId": "recorded"}


class WorkflowIRCompilerTests(unittest.TestCase):
    def test_same_operations_compile_advertising_and_admin_form_scenarios(self):
        scenarios = [
            {
                "version": 1,
                "operations": [
                    {"id": "open", "operation": "click-in-scope", "scope": locator("menu", "Create menu"), "target": locator("menuitem", "Campaign")},
                    {"id": "condition", "operation": "ensure-control-state", "scope": locator("group", "Goal methods"), "target": locator("checkbox", "Website visits"), "desiredState": "checked"},
                    {"id": "fill", "operation": "fill-from-config", "scope": locator("group", "Goal methods"), "target": locator("textbox", "Website"), "configKey": "website"},
                    {"id": "locations", "operation": "set-exact-collection", "target": locator("table", "Selected locations"), "configKey": "locations", "evidence": {"selectedItem": locator("row", "{value}"), "removeControl": locator("button", "Remove {value}"), "input": locator("combobox", "Add location"), "candidate": locator("option", "{value}")}},
                    {"id": "terminal", "operation": "verify-stage", "target": locator("main", "Keywords and ads")},
                ],
            },
            {
                "version": 1,
                "operations": [
                    {"id": "open", "operation": "click-in-scope", "scope": locator("row", "Customer 42"), "target": locator("button", "Edit")},
                    {"id": "condition", "operation": "ensure-control-state", "scope": locator("dialog", "Invoice settings"), "target": locator("checkbox", "Needs invoice"), "desiredState": "checked"},
                    {"id": "fill", "operation": "fill-from-config", "scope": locator("dialog", "Invoice settings"), "target": locator("textbox", "Tax number"), "configKey": "tax_number"},
                    {"id": "recipients", "operation": "set-exact-collection", "target": locator("list", "Recipients"), "configKey": "recipients", "evidence": {"selectedItem": locator("listitem", "{value}"), "removeControl": locator("button", "Remove {value}"), "input": locator("textbox", "Add recipient"), "addControl": locator("button", "Add")}},
                    {"id": "terminal", "operation": "verify-stage", "target": locator("heading", "Review")},
                ],
            },
        ]
        for scenario in scenarios:
            source = compile_ir(scenario)
            ast.parse(source)
            self.assertIn("is_checked", source)
            self.assertIn("input_value", source)
            self.assertIn("scope.get_by_role", source)
            self.assertIn("set_exact_collection", source)
            self.assertIn("read_collection", source)
            self.assertNotIn("control.set_exact_collection", source)

    def test_ir_vocabulary_contains_no_platform_specific_operation(self):
        self.assertRaises(ValueError, validate_ir, {"version": 1, "operations": [{"id": "x", "operation": "google-location", "target": locator("button", "x")} ]})

    def test_compiles_aria_labelled_non_role_container(self):
        ir = {"version": 1, "operations": [{"id": "x", "operation": "verify-stage", "target": {"by": "aria-label", "name": "Selected languages", "exact": True}}]}
        source = compile_ir(ir)
        self.assertIn("locator('[aria-label=\"Selected languages\"]')", source)

    def test_rejects_dom_tag_as_aria_role(self):
        self.assertRaises(ValueError, validate_ir, {"version": 1, "operations": [{"id": "x", "operation": "verify-stage", "target": locator("div", "Selected languages")} ]})

    def test_compiles_nested_semantic_leaf_without_using_an_index(self):
        ir = {"version": 1, "operations": [{"id": "x", "operation": "verify-stage", "target": {**locator("option", "Clicks"), "leaf": True}}]}
        source = compile_ir(ir)
        self.assertIn("filter(has_not=page.get_by_role('option'))", source)
        self.assertNotIn(".nth(", source)

    def test_compiles_unnamed_scope_from_stable_descendant_anchor(self):
        ir = {"version": 1, "operations": [{
            "id": "x", "operation": "click-in-scope",
            "scope": locator("menu", "Campaign Ad group Assets"),
            "scopeAnchor": locator("menuitem", "Ad group"),
            "target": locator("menuitem", "Campaign"),
        }]}
        source = compile_ir(ir)
        self.assertIn("page.get_by_role('menu').filter(has=page.get_by_role('menuitem', name='Ad group'", source)
        self.assertNotIn("get_by_role('menu', name='Campaign Ad group Assets'", source)

    def test_collection_reader_collapses_repeated_value_suffix(self):
        ir = {"version": 1, "operations": [{
            "id": "languages", "operation": "set-exact-collection", "target": locator("region", "Languages"),
            "configKey": "languages", "evidence": {
                "selectedItem": locator("listitem", "{value}"),
                "removeControl": {**locator("button", "Remove {value}"), "exact": False, "operationNameMayAppendValue": True},
                "input": locator("combobox", "Language"), "candidate": locator("option", "{value}"),
            },
        }]}
        source = compile_ir(ir)
        self.assertIn("words[:len(words)//2] == words[len(words)//2:]", source)
        self.assertIn("words[:width] == words[-width:]", source)

    def test_collection_reads_value_from_item_when_remove_button_is_generic(self):
        ir = {"version": 1, "operations": [{
            "id": "locations", "operation": "set-exact-collection", "target": locator("region", "Locations"),
            "configKey": "locations", "evidence": {
                "selectedItem": locator("listitem", "{value} Menu Remove"),
                "removeControl": {**locator("button", "Remove"), "exact": False},
                "input": locator("combobox", "Search"), "candidate": locator("option", "{value}"),
            },
        }]}
        source = compile_ir(ir)
        self.assertIn("unicodedata.category(char) != 'Cf'", source)
        self.assertIn("return ' '.join(value.split())", source)
        self.assertIn("value_spec = spec if '{value}' in template else evidence['selectedItem']", source)
        self.assertIn("remove_controls = page.get_by_role(spec['role']", source)
        self.assertIn("members = collection.get_by_role(value_spec['role'])", source)
        self.assertIn("members.filter(has=remove_controls).filter(has_not=members)", source)
        self.assertNotIn("ancestor::*[@role=", source)
        self.assertIn("selected = await selected_member(collection, evidence, value", source)
        self.assertIn("nested = candidate.locator(f'[role=\"{value_spec[\"role\"]}\"]')", source)
        self.assertIn("if await nested.count() == 0: matches.append(candidate)", source)
        self.assertIn("return matches[-1]", source)
        self.assertIn("if value in await read_collection(collection, evidence, description)", source)
        self.assertIn("if value not in await read_collection(collection, evidence, description)", source)
        self.assertNotIn("await remove.wait_for(state='hidden')", source)

    def test_overlay_close_waits_for_attribute_or_visible_candidates_to_clear(self):
        ir = {"version": 1, "operations": [{
            "id": "languages", "operation": "set-exact-collection", "target": locator("region", "Languages"),
            "configKey": "languages", "evidence": {
                "selectedItem": locator("listitem", "{value}"),
                "removeControl": locator("button", "Remove {value}"),
                "input": locator("combobox", "Language"), "candidate": locator("option", "{value}"),
                "closeCandidateOverlay": True,
            },
        }]}
        source = compile_ir(ir)
        self.assertIn("for _ in range(30):", source)
        self.assertIn("expanded_closed or not visible_candidate", source)
        self.assertIn("await page.wait_for_timeout(100)", source)
        self.assertNotIn("if await field.get_attribute('aria-expanded') == 'true':\n                    await control.safe_stop", source)

    def test_equivalent_semantic_set_uses_guarded_visible_candidate(self):
        ir = {"version": 1, "operations": [{
            "id": "asset", "operation": "click-in-scope",
            "target": {**locator("button", "asset.png"), "equivalentMatchesAllowed": True},
        }]}
        source = compile_ir(ir)
        self.assertIn("one_equivalent", source)
        self.assertIn("if await candidate.is_visible() and await candidate.is_enabled()", source)

    def test_evidence_gated_reveal_scrolls_until_virtualized_target_exists(self):
        ir = {"version": 1, "operations": [{
            "id": "locations", "operation": "set-exact-collection", "target": locator("region", "Locations"),
            "configKey": "locations", "revealByScrolling": True,
            "evidence": {"selectedItem": locator("listitem", "{value}"), "removeControl": locator("button", "Remove {value}"), "input": locator("combobox", "Search"), "candidate": locator("option", "{value}")},
        }]}
        source = compile_ir(ir)
        self.assertIn("async def one_revealed", source)
        self.assertIn("el.scrollHeight > el.clientHeight + 20", source)
        self.assertIn("target = await one_revealed", source)

    def test_reveals_and_opens_collapsed_collection_before_reading_it(self):
        ir = {"version": 1, "operations": [{
            "id": "locations", "operation": "set-exact-collection", "target": locator("region", "Locations editor"),
            "configKey": "locations", "revealByScrolling": True,
            "evidence": {"openControl": locator("button", "Locations"), "selectedItem": locator("listitem", "{value}"), "removeControl": locator("button", "Remove {value}"), "input": locator("combobox", "Search"), "candidate": locator("option", "{value}")},
        }]}
        source = compile_ir(ir)
        self.assertIn("opener = await one_revealed(page.get_by_role('button', name='Locations'", source)
        self.assertIn("await opener.click()", source)
        self.assertIn("target = await one(page.get_by_role('region', name='Locations editor'", source)
        self.assertIn("const el = candidates[0]", source)
        self.assertNotIn("for (const el of candidates)", source)

    def test_collection_container_is_anchored_by_its_recorded_input(self):
        ir = {"version": 1, "operations": [{
            "id": "locations", "operation": "set-exact-collection", "target": locator("region", "mutable full summary"),
            "configKey": "locations",
            "evidence": {"containerAnchor": locator("combobox", "Search locations"), "selectedItem": locator("listitem", "{value}"), "removeControl": locator("button", "Remove {value}"), "input": locator("combobox", "Search locations"), "candidate": locator("option", "{value}")},
        }]}
        source = compile_ir(ir)
        self.assertIn("page.get_by_role('region').filter(has=page.get_by_role('combobox', name='Search locations'", source)
        self.assertNotIn("get_by_role('region', name='mutable full summary'", source)


if __name__ == "__main__":
    unittest.main()
