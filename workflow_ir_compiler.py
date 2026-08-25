"""Small deterministic compiler experiment for platform-neutral workflow operations."""

from __future__ import annotations

import json
from pathlib import Path


ARIA_ROLES = {
    "alert", "button", "checkbox", "combobox", "dialog", "form", "grid", "gridcell", "group",
    "heading", "link", "list", "listbox", "listitem", "main", "menu", "menuitem", "option",
    "radio", "region", "row", "rowheader", "searchbox", "switch", "tab", "table", "textbox",
}


OPERATIONS = {"click-in-scope", "ensure-control-state", "fill-from-config", "set-exact-collection", "verify-stage", "verify-absent"}


def validate_ir(data: dict) -> None:
    if data.get("version") != 1 or not isinstance(data.get("operations"), list):
        raise ValueError("workflow IR requires version=1 and operations[]")
    ids = set()
    for index, item in enumerate(data["operations"]):
        if item.get("operation") not in OPERATIONS:
            raise ValueError(f"operations[{index}] has unsupported operation")
        if not item.get("id") or item["id"] in ids:
            raise ValueError(f"operations[{index}] requires a unique id")
        ids.add(item["id"])
        target = item.get("target") or {}
        if not target.get("name") or not (target.get("role") in ARIA_ROLES or target.get("by") in {"aria-label", "placeholder", "recorded-row-anchor"}):
            raise ValueError(f"operations[{index}] requires an ARIA role or aria-label locator")
        if item.get("scopeAnchor") and not item.get("scope"):
            raise ValueError("scopeAnchor requires scope")
        if item.get("scopeAnchor") and not item.get("scope", {}).get("role"):
            raise ValueError("scopeAnchor requires a role-based scope")
        if item["operation"] == "ensure-control-state" and item.get("desiredState") not in {"checked", "unchecked"}:
            raise ValueError("ensure-control-state requires desiredState")
        if item["operation"] in {"fill-from-config", "set-exact-collection"} and not item.get("configKey"):
            raise ValueError(f"{item['operation']} requires configKey")
        if item["operation"] == "set-exact-collection" and not item.get("evidence"):
            raise ValueError("set-exact-collection requires evidence")
        if item["operation"] == "set-exact-collection":
            evidence = item["evidence"]
            for key in ("selectedItem", "removeControl", "input"):
                if not evidence.get(key):
                    raise ValueError(f"set-exact-collection requires evidence.{key}")
            if not evidence.get("candidate") and not evidence.get("addControl"):
                raise ValueError("set-exact-collection requires an add mechanism")


def _locator(owner: str, spec: dict) -> str:
    if spec.get("by") == "aria-label":
        selector = f'[aria-label={json.dumps(spec["name"], ensure_ascii=False)}]'
        return f"{owner}.locator({selector!r})"
    if spec.get("by") == "recorded-row-anchor":
        anchor = f"{owner}.get_by_text({spec['name']!r}, exact=True)"
        row = f"{anchor}.locator('xpath=ancestor-or-self::*[.//*[@role={json.dumps(spec['role'])}] or .//textarea or .//input][1]')"
        return f"{row}.get_by_role({spec['role']!r})"
    if spec.get("by") == "placeholder":
        return f"{owner}.get_by_placeholder({spec['name']!r}, exact={spec.get('exact', True)!r})"
    base = f'{owner}.get_by_role({spec["role"]!r}, name={spec["name"]!r}, exact={spec.get("exact", True)!r})'
    if spec.get("leaf"):
        return f"{base}.filter(has_not={owner}.get_by_role({spec['role']!r}))"
    return base


def compile_ir(data: dict) -> str:
    validate_ir(data)
    lines = [
        "import unicodedata",
        "",
        "async def run_generated(page, config, control, diagnostics=None):",
        "    async def one(locator, description):",
        "        await locator.first.wait_for(state='visible')",
        "        if await locator.count() != 1:",
        "            await control.safe_stop(f'{description}: expected one target')",
        "            raise RuntimeError(description)",
        "        return locator",
    ]
    if any(item.get("target", {}).get("equivalentMatchesAllowed") for item in data["operations"]):
        lines.extend([
            "    async def one_equivalent(locator, description):",
            "        await locator.first.wait_for(state='visible')",
            "        visible = []",
            "        for index in range(await locator.count()):",
            "            candidate = locator.nth(index)",
            "            if await candidate.is_visible() and await candidate.is_enabled(): visible.append(candidate)",
            "        if not visible:",
            "            await control.safe_stop(f'{description}: expected at least one visible enabled equivalent target')",
            "            raise RuntimeError(description)",
            "        return visible[0]",
        ])
    if any(item.get("revealByScrolling") for item in data["operations"]):
        lines.extend([
            "    async def one_revealed(locator, description):",
            "        for _ in range(12):",
            "            if await locator.first.is_visible():",
            "                return await one(locator, description)",
            "            moved = await page.evaluate(\"\"\"() => {",
            "                const candidates = [...document.querySelectorAll('*')].filter(el => {",
            "                    const style = getComputedStyle(el);",
            "                    return el.scrollHeight > el.clientHeight + 20 && ['auto', 'scroll'].includes(style.overflowY);",
            "                }).sort((a, b) => (b.clientWidth * b.clientHeight) - (a.clientWidth * a.clientHeight));",
            "                const el = candidates[0];",
            "                if (!el) return false;",
            "                const before = el.scrollTop;",
            "                el.scrollTop = Math.min(el.scrollHeight, before + Math.min(250, Math.max(120, el.clientHeight * 0.2)));",
            "                return el.scrollTop !== before;",
            "            }\"\"\")",
            "            await page.wait_for_timeout(150)",
            "            if not moved: break",
            "        return await one(locator, description)",
        ])
    if any(item["operation"] == "set-exact-collection" for item in data["operations"]):
        lines.extend([
            "    def dynamic(owner, spec, value):",
            "        name = spec['name'].replace('{value}', value)",
            "        if spec.get('by') == 'aria-label':",
            "            escaped = name.replace('\\\\', '\\\\\\\\').replace(chr(34), '\\\\' + chr(34))",
            "            return owner.locator(f'[aria-label=\"{escaped}\"]')",
            "        return owner.get_by_role(spec['role'], name=name, exact=spec.get('exact', True))",
            "    def normalize_collection_text(value):",
            "        value = ''.join(char for char in str(value or '') if unicodedata.category(char) != 'Cf')",
            "        return ' '.join(value.split())",
            "    def collection_value(name, template):",
            "        name = normalize_collection_text(name)",
            "        template = normalize_collection_text(template)",
            "        prefix, suffix = template.split('{value}', 1)",
            "        if not (name.startswith(prefix) and name.endswith(suffix)):",
            "            return None",
            "        end = len(name) - len(suffix) if suffix else len(name)",
            "        value = name[len(prefix):end].strip()",
            "        words = value.split()",
            "        if words and len(words) % 2 == 0 and words[:len(words)//2] == words[len(words)//2:]:",
            "            value = ' '.join(words[:len(words)//2])",
            "        else:",
            "            for width in range((len(words) - 1) // 2, 0, -1):",
            "                if words[:width] == words[-width:]:",
            "                    value = ' '.join(words[:width])",
            "                    break",
            "        return value",
            "    def selected_candidates(collection, evidence):",
            "        spec = evidence['removeControl']",
            "        value_spec = spec if '{value}' in spec['name'] else evidence['selectedItem']",
            "        if value_spec is spec:",
            "            return collection.get_by_role(spec['role']), value_spec",
            "        remove_controls = page.get_by_role(spec['role'], name=spec['name'], exact=spec.get('exact', True))",
            "        members = collection.get_by_role(value_spec['role'])",
            "        return members.filter(has=remove_controls).filter(has_not=members), value_spec",
            "    async def read_collection(collection, evidence, description):",
            "        spec = evidence['removeControl']",
            "        template = spec['name']",
            "        value_spec = spec if '{value}' in template else evidence['selectedItem']",
            "        template = value_spec['name']",
            "        if '{value}' not in template:",
            "            await control.safe_stop(description + ': neither remove control nor selected item identifies the value')",
            "            raise RuntimeError(description)",
            "        candidates, value_spec = selected_candidates(collection, evidence)",
            "        await candidates.first.wait_for(state='visible')",
            "        values = set()",
            "        for index in range(await candidates.count()):",
            "            candidate = candidates.nth(index)",
            "            name = (await candidate.get_attribute('aria-label')) or (await candidate.inner_text())",
            "            value = collection_value(name, template)",
            "            if value is not None: values.add(value)",
            "        return values",
            "    async def selected_member(collection, evidence, value, description):",
            "        candidates, value_spec = selected_candidates(collection, evidence)",
            "        await candidates.first.wait_for(state='visible')",
            "        matches = []",
            "        for index in range(await candidates.count()):",
            "            candidate = candidates.nth(index)",
            "            name = (await candidate.get_attribute('aria-label')) or (await candidate.inner_text())",
            "            if collection_value(name, value_spec['name']) == value:",
            "                nested = candidate.locator(f'[role=\"{value_spec[\"role\"]}\"]')",
            "                if await nested.count() == 0: matches.append(candidate)",
            "        if not matches:",
            "            await control.safe_stop(f'{description}: expected selected member {value}; found=0')",
            "            raise RuntimeError(description)",
            "        return matches[-1]",
            "    async def set_exact_collection(collection, desired, evidence, description):",
            "        actual = await read_collection(collection, evidence, description)",
            "        for value in sorted(desired - actual):",
            "            input_owner = page if evidence.get('inputOwner') == 'page' else collection",
            "            field = await one(dynamic(input_owner, evidence['input'], value), description + ': input')",
            "            await field.fill(value)",
            "            candidate_scope = None",
            "            if evidence.get('candidateScope'):",
            "                candidate_scope = await one(dynamic(page, evidence['candidateScope'], value), description + ': candidate scope ' + value)",
            "            if evidence.get('candidate'):",
            "                candidate = await one(dynamic(page, evidence['candidate'], value), description + ': candidate ' + value)",
            "                await candidate.click()",
            "            if evidence.get('addControl'):",
            "                add_owner = candidate_scope if evidence.get('addControlOwner') == 'candidate' else collection",
            "                add = await one(dynamic(add_owner, evidence['addControl'], value), description + ': add')",
            "                await add.click()",
            "            added = False",
            "            for _ in range(30):",
            "                if value in await read_collection(collection, evidence, description):",
            "                    added = True",
            "                    break",
            "                await page.wait_for_timeout(100)",
            "            if not added:",
            "                await control.safe_stop(description + ': added member was not observed: ' + value)",
            "                raise RuntimeError(description)",
            "            if evidence.get('closeCandidateOverlay') and await field.get_attribute('aria-expanded') == 'true':",
            "                await field.press('Escape')",
            "                overlay_closed = False",
            "                for _ in range(30):",
            "                    expanded_closed = await field.get_attribute('aria-expanded') != 'true'",
            "                    visible_candidate = False",
            "                    candidate_role = (evidence.get('candidate') or {}).get('role')",
            "                    if candidate_role:",
            "                        candidates = page.get_by_role(candidate_role)",
            "                        for candidate_index in range(await candidates.count()):",
            "                            if await candidates.nth(candidate_index).is_visible():",
            "                                visible_candidate = True",
            "                                break",
            "                    overlay_closed = expanded_closed or not visible_candidate",
            "                    if overlay_closed:",
            "                        break",
            "                    await page.wait_for_timeout(100)",
            "                if not overlay_closed:",
            "                    await control.safe_stop(description + ': candidate overlay remained open')",
            "                    raise RuntimeError(description)",
            "        for value in sorted(actual - desired):",
            "            if '{value}' in evidence['removeControl']['name']:",
            "                remove = await one(dynamic(collection, evidence['removeControl'], value), description + ': remove ' + value)",
            "            else:",
            "                selected = await selected_member(collection, evidence, value, description + ': selected ' + value)",
            "                remove = await one(dynamic(selected, evidence['removeControl'], value), description + ': remove ' + value)",
            "            await remove.click()",
            "            removed = False",
            "            for _ in range(30):",
            "                if value not in await read_collection(collection, evidence, description):",
            "                    removed = True",
            "                    break",
            "                await page.wait_for_timeout(100)",
            "            if not removed:",
            "                await control.safe_stop(description + ': removed member remained present: ' + value)",
            "                raise RuntimeError(description)",
            "        final = await read_collection(collection, evidence, description)",
            "        if final != desired:",
            "            await control.safe_stop(f'{description}: exact collection mismatch; expected={sorted(desired)}, actual={sorted(final)}')",
            "            raise RuntimeError(description)",
        ])
    for item in data["operations"]:
        lines.append(f"    if diagnostics is not None: diagnostics.step({item['id']!r}, {item['operation']!r}, safe_to_retry={item.get('risk') != 'side-effect'!r})")
        owner = "page"
        if item.get("scope"):
            if item.get("scopeAnchor"):
                role_scope = f"page.get_by_role({item['scope']['role']!r})"
                anchored_scope = f"{role_scope}.filter(has={_locator('page', item['scopeAnchor'])})"
                lines.append(f"    scope = await one({anchored_scope}, {item['id']!r})")
            else:
                lines.append(f"    scope = await one({_locator('page', item['scope'])}, {item['id']!r})")
            owner = "scope"
        operation = item["operation"]
        if operation == "set-exact-collection" and (item.get("evidence") or {}).get("openControl"):
            open_locator = _locator("page", item["evidence"]["openControl"])
            open_helper = "one_revealed" if item.get("revealByScrolling") else "one"
            lines.append(f"    opener = await {open_helper}({open_locator}, {item['id']!r} + ': open collection')")
            lines.append("    await opener.click()")
        if operation == "verify-absent":
            lines.append(f"    target = {_locator(owner, item['target'])}")
        elif operation == "set-exact-collection" and (item.get("evidence") or {}).get("containerAnchor"):
            container = f"{owner}.get_by_role({item['target']['role']!r})"
            anchored = f"{container}.filter(has={_locator(owner, item['evidence']['containerAnchor'])})"
            lines.append(f"    target = await one({anchored}, {item['id']!r})")
        elif item.get("revealByScrolling") and not (operation == "set-exact-collection" and (item.get("evidence") or {}).get("openControl")):
            lines.append(f"    target = await one_revealed({_locator(owner, item['target'])}, {item['id']!r})")
        elif item.get("target", {}).get("equivalentMatchesAllowed"):
            lines.append(f"    target = await one_equivalent({_locator(owner, item['target'])}, {item['id']!r})")
        else:
            lines.append(f"    target = await one({_locator(owner, item['target'])}, {item['id']!r})")
        if operation == "click-in-scope":
            if item.get("risk") == "side-effect":
                lines.append(f"    await control.checkpoint({item['id']!r}, 'Execute recorded click', risk='side-effect')")
            lines.append("    await target.click()")
        elif operation == "ensure-control-state":
            desired = item["desiredState"] == "checked"
            lines.extend([f"    if await target.is_checked() is not {desired!r}:", "        await target.click()", f"    if await target.is_checked() is not {desired!r}:", f"        await control.safe_stop({item['id']!r} + ': state mismatch')"])
        elif operation == "fill-from-config":
            lines.extend([f"    value = config[{item['configKey']!r}]", "    if await target.input_value() != value:", "        await target.fill(value)", "    if await target.input_value() != value:", f"        await control.safe_stop({item['id']!r} + ': value mismatch')"])
        elif operation == "set-exact-collection":
            lines.extend([
                f"    configured = config[{item['configKey']!r}]",
                "    if isinstance(configured, str):",
                f"        await control.safe_stop({item['id']!r} + ': collection config must be a list')",
                f"        raise RuntimeError({item['id']!r})",
                "    desired = set(configured)",
                f"    await set_exact_collection(collection=target, desired=desired, evidence={item['evidence']!r}, description={item['id']!r})",
            ])
        elif operation == "verify-stage":
            lines.append(f"    # {item['id']}: visibility and uniqueness above are authoritative stage evidence")
        elif operation == "verify-absent":
            lines.extend([
                "    await target.first.wait_for(state='hidden')",
                "    if await target.first.is_visible():",
                f"        await control.safe_stop({item['id']!r} + ': terminal element remained visible')",
                f"        raise RuntimeError({item['id']!r})",
            ])
    return "\n".join(lines) + "\n"


def compile_file(source: Path, output: Path) -> None:
    output.write_text(compile_ir(json.loads(source.read_text(encoding="utf-8"))), encoding="utf-8")
