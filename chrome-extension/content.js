(() => {
  if (window.__localActionRecorderInstalled) return;
  window.__localActionRecorderInstalled = true;

  let status = "idle";
  let lastInput = new WeakMap();
  let scrollTimers = new WeakMap();
  let pendingSelections = new WeakMap();
  let replayAborted = false;

  chrome.runtime.sendMessage({ type: "GET_STATE" }, (response) => {
    status = response?.state?.status || "idle";
    chrome.runtime.sendMessage({ type: "CONTENT_READY", url: location.href });
  });

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.type === "RECORDER_PING") {
      sendResponse({ ok: true, status, url: location.href });
      return;
    }
    if (message.type === "CHECK_REPLAY_START") {
      const located = findRecordedElement(message.step);
      if (!located) {
        sendResponse({ ok: true, found: false, reason: "未找到第1步目标" });
      } else {
        const state = actionability(located.element);
        sendResponse({ ok: true, found: true, actionable: state.ok, reason: state.reason, target: message.step?.element?.name || message.step?.element?.text || message.step?.element?.tag });
      }
      return;
    }
    if (message.type === "RECORDER_STATUS") status = message.status;
    if (message.type === "PREVIEW_STEPS") {
      previewSteps(message.steps || [], message.delay || 900)
        .then((result) => sendResponse(result))
        .catch((error) => sendResponse({ ok: false, error: String(error) }));
      return true;
    }
    if (message.type === "RUN_STEPS") {
      replayAborted = false;
      runSteps(message.steps || [], message.delay || 350)
        .then((result) => sendResponse(result))
        .catch((error) => sendResponse({ ok: false, error: String(error) }));
      return true;
    }
    if (message.type === "ABORT_REPLAY") {
      replayAborted = true;
      sendResponse({ ok: true });
      return;
    }
  });

  const isElement = (value) => value && value.nodeType === Node.ELEMENT_NODE;
  const cssEscape = (value) => CSS.escape(String(value));

  function isSensitive(element) {
    if (!element) return false;
    const type = (element.getAttribute("type") || "").toLowerCase();
    const text = [
      element.getAttribute("name"),
      element.getAttribute("id"),
      element.getAttribute("autocomplete"),
      element.getAttribute("aria-label"),
      element.getAttribute("placeholder")
    ].filter(Boolean).join(" ").toLowerCase();
    return type === "password" || /password|passwd|密码|验证码|verification|otp|token|secret/.test(text);
  }

  function cleanText(value, max = 120) {
    return String(value || "").replace(/\s+/g, " ").trim().slice(0, max);
  }

  function visibleText(element) {
    return cleanText(element.innerText || element.textContent || "");
  }

  function isVisible(element) {
    if (!element?.getBoundingClientRect) return false;
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
  }

  const SENSITIVE_QUERY_KEYS = new Set([
    "act", "business_id", "selected_campaign_ids", "selected_adset_ids", "selected_ad_ids",
    "campaign_id", "adset_id", "ad_id", "account_id", "date", "insights_date"
  ]);

  function sanitizedUrl(value) {
    try {
      const parsed = new URL(value);
      const redactedQueryKeys = [];
      for (const key of [...parsed.searchParams.keys()]) {
        if (SENSITIVE_QUERY_KEYS.has(key.toLowerCase()) || /(?:account|business|campaign|adset|ad)_?ids?$/i.test(key)) {
          parsed.searchParams.delete(key);
          redactedQueryKeys.push(key);
        }
      }
      parsed.hash = "";
      return {
        value: parsed.toString(),
        privacy: { redacted: redactedQueryKeys.length > 0, redactedQueryKeys: [...new Set(redactedQueryKeys)] }
      };
    } catch (_) {
      return { value: String(value || "").split("#")[0], privacy: { redacted: false, redactedQueryKeys: [] } };
    }
  }

  function controlDescriptor(element) {
    return {
      tag: element.tagName.toLowerCase(),
      role: element.getAttribute("role") || implicitRole(element),
      accessibleName: accessibleName(element),
      ariaLabel: cleanText(element.getAttribute("aria-label") || ""),
      placeholder: cleanText(element.getAttribute("placeholder") || ""),
      contenteditable: element.getAttribute("contenteditable") === "true",
      enabled: !Boolean(element.disabled || element.getAttribute("aria-disabled") === "true"),
      checked: typeof element.checked === "boolean" ? element.checked : element.getAttribute("aria-checked") === "true" ? true : null,
      selected: element.getAttribute("aria-selected") === "true" ? true : null
    };
  }

  function pageStateSnapshot() {
    const dialogs = [...document.querySelectorAll('[role="dialog"],[role="alertdialog"]')].filter(isVisible);
    const scope = dialogs.at(-1) || document.body;
    const headings = [...scope.querySelectorAll('h1,h2,h3,[role="heading"]')]
      .filter(isVisible).map((node) => visibleText(node)).filter(Boolean).slice(0, 12);
    const wizardSteps = [...scope.querySelectorAll('[role="list"] [role="button"],[role="listitem"] [role="button"]')]
      .filter(isVisible).map((node) => accessibleName(node) || visibleText(node)).filter(Boolean).slice(0, 16);
    const currentStep = wizardSteps.find((step) => headings.includes(step)) || null;
    const buttons = [...scope.querySelectorAll('button,[role="button"]')]
      .filter(isVisible).map(controlDescriptor).filter((item) => item.accessibleName).slice(0, 40);
    const fields = [...scope.querySelectorAll('input,textarea,select,[contenteditable="true"],[role="textbox"],[role="combobox"]')]
      .filter(isVisible).map(controlDescriptor).slice(0, 30);
    const scopeText = cleanText(scope.innerText || "", 2000);
    const selectedMatch = scopeText.match(/已选择\s*(\d+)\s*个/);
    return {
      capturedAt: new Date().toISOString(),
      dialogDepth: dialogs.length,
      dialogHeadings: headings,
      wizard: { currentStep, availableSteps: [...new Set(wizardSteps)] },
      assetSelectionCount: selectedMatch ? Number(selectedMatch[1]) : null,
      buttons,
      fields
    };
  }

  function implicitRole(element) {
    const tag = element.tagName.toLowerCase();
    const type = (element.getAttribute("type") || "").toLowerCase();
    if (tag === "button") return "button";
    if (tag === "a" && element.hasAttribute("href")) return "link";
    if (tag === "select") return "combobox";
    if (element.closest?.('[role="listbox"]') && /(?:^|-)item$/.test(tag)) return "option";
    if (tag === "textarea") return "textbox";
    if (tag === "input" && ["checkbox", "radio"].includes(type)) return type;
    if (tag === "input" && !["button", "submit", "reset", "hidden", "file"].includes(type)) return "textbox";
    return null;
  }

  function accessibleName(element) {
    const labelledBy = element.getAttribute("aria-labelledby");
    if (labelledBy) {
      const value = labelledBy.split(/\s+/).map((id) => document.getElementById(id)?.textContent || "").join(" ");
      if (cleanText(value)) return cleanText(value);
    }
    const aria = element.getAttribute("aria-label");
    if (aria) return cleanText(aria);
    if (element.labels?.length) return cleanText([...element.labels].map((label) => label.innerText).join(" "));
    return cleanText(element.getAttribute("title") || element.getAttribute("placeholder") || visibleText(element));
  }

  function inferredControlName(element) {
    const explicit = accessibleName(element);
    if (explicit) return explicit;
    const dialog = element.closest?.('[role="dialog"]');
    if (!dialog) return "";
    const rect = element.getBoundingClientRect();
    const dialogRect = dialog.getBoundingClientRect();
    const centerX = rect.left + rect.width / 2;
    const centerY = rect.top + rect.height / 2;
    const nearTopRight = dialogRect.right - centerX < 90 && centerY - dialogRect.top < 90;
    if (nearTopRight && rect.width <= 80 && rect.height <= 80) return "关闭弹窗（无语义图标）";
    return "";
  }

  function compactRowContext(element) {
    const ownName = cleanText(`${accessibleName(element)} ${visibleText(element)}`);
    let node = element.parentElement;
    for (let depth = 0; node && depth < 7; depth += 1, node = node.parentElement) {
      const rect = node.getBoundingClientRect();
      const text = visibleText(node);
      if (!rect.width || !rect.height || rect.height > 130 || rect.width < 120 || text.length < 1 || text.length > 90) continue;
      const anchor = cleanText(text.replace(ownName, ""));
      if (anchor && anchor !== ownName) {
        return {
          anchor,
          relativeCenter: {
            x: Number(((element.getBoundingClientRect().left + element.getBoundingClientRect().width / 2 - rect.left) / rect.width).toFixed(4)),
            y: Number(((element.getBoundingClientRect().top + element.getBoundingClientRect().height / 2 - rect.top) / rect.height).toFixed(4))
          }
        };
      }
    }
    return null;
  }

  function scopeIdentity(element) {
    const scopes = [];
    const landmark = element.closest?.('main,[role="main"],form,[role="form"],[role="region"],[role="dialog"],[role="listbox"]');
    if (landmark) {
      scopes.push({
        role: landmark.getAttribute("role") || landmark.tagName.toLowerCase(),
        name: accessibleName(landmark) || null
      });
    }
    let node = element.parentElement;
    for (let depth = 0; node && depth < 8; depth += 1, node = node.parentElement) {
      const heading = node.querySelector?.(':scope > h1,:scope > h2,:scope > h3,:scope > [role="heading"]');
      if (heading && isVisible(heading)) {
        const name = visibleText(heading);
        if (name && !scopes.some((item) => item.heading === name)) scopes.push({ heading: name });
      }
    }
    return scopes.slice(0, 4);
  }

  function structuralScopeChain(element) {
    const selectors = [
      '[role="row"]', 'tr', '[role="listitem"]', 'li', '[role="group"]',
      'fieldset', '[role="dialog"]', '[role="listbox"]', '[role="menu"]',
      '[role="region"]', 'form', 'main', '[role="main"]'
    ];
    const chain = [];
    let node = element.parentElement;
    for (let depth = 0; node && depth < 12; depth += 1, node = node.parentElement) {
      if (!selectors.some((selector) => node.matches?.(selector))) continue;
      const role = node.getAttribute("role") || implicitRole(node) || node.tagName.toLowerCase();
      const name = accessibleName(node) || cleanText(node.innerText || "", 160) || null;
      chain.push({ role, name, depth, childCount: node.children.length });
      if (chain.length >= 6) break;
    }
    return chain;
  }

  function normalizedBusinessName(value) {
    const iconWords = /\b(?:delete|check|check_box|check_box_outline_blank|radio_button_checked|radio_button_unchecked|expand_more|expand_less|arrow_drop_down|search|help_outline|more_vert|close|link|add|remove)\b/gi;
    return cleanText(String(value || "").replace(iconWords, " "), 160);
  }

  function semanticScopedStrategies(element) {
    const strategies = [];
    const targetRole = element.getAttribute("role") || implicitRole(element);
    const rawName = accessibleName(element);
    const businessName = normalizedBusinessName(rawName);
    if (!targetRole || !businessName) return strategies;

    const optionScope = element.closest?.('[role="listbox"],[role="menu"]');
    if (optionScope && ["option", "menuitem"].includes(targetRole)) {
      const matches = [...optionScope.querySelectorAll('*')].filter((node) =>
        isVisible(node) && (node.getAttribute("role") || implicitRole(node)) === targetRole &&
        normalizedBusinessName(accessibleName(node)) === businessName
      );
      strategies.push({
        kind: "collection-option",
        scope: { role: optionScope.getAttribute("role") || implicitRole(optionScope), name: accessibleName(optionScope) || null },
        target: { role: targetRole, businessName, rawName },
        matchCount: matches.length, matchedRecordedTarget: matches.includes(element),
        accepted: matches.length === 1 && matches[0] === element, verifiedAtRecording: true
      });
    }

    let row = element.closest?.('[role="row"],tr');
    if (row && ["button", "menuitem", "option"].includes(targetRole)) {
      const matches = [...row.querySelectorAll('*')].filter((node) =>
        isVisible(node) && (node.getAttribute("role") || implicitRole(node)) === targetRole &&
        normalizedBusinessName(accessibleName(node)) === businessName
      );
      const firstCell = row.querySelector?.('[role="cell"],td,[role="rowheader"],th');
      strategies.push({
        kind: "business-row-action",
        scope: {
          role: row.getAttribute("role") || implicitRole(row) || "row",
          name: accessibleName(row) || cleanText(row.innerText || "", 160),
          businessAnchor: firstCell ? normalizedBusinessName(accessibleName(firstCell) || visibleText(firstCell)) : null
        },
        target: { role: targetRole, businessName, rawName },
        matchCount: matches.length, matchedRecordedTarget: matches.includes(element),
        accepted: matches.length === 1 && matches[0] === element, verifiedAtRecording: true
      });
    }
    return strategies;
  }

  function collectionItemContainer(control) {
    const explicit = control.closest?.('[role="listitem"],[role="row"],tr,li,[role="option"]');
    if (explicit) {
      return { element: explicit, role: explicit.getAttribute("role") || implicitRole(explicit) || (explicit.tagName.toLowerCase() === "tr" ? "row" : "listitem"), normalizedFrom: null };
    }
    let node = control.parentElement;
    for (let depth = 0; node && depth < 6; depth += 1, node = node.parentElement) {
      const tag = node.tagName?.toLowerCase?.() || "";
      if (!tag.includes("-") || !node.parentElement) continue;
      const peers = [...node.parentElement.children].filter((candidate) => candidate.tagName === node.tagName && isVisible(candidate));
      const removablePeers = peers.filter((candidate) => [...candidate.querySelectorAll('button,[role="button"],[aria-label]')].some((candidateControl) =>
        /^(?:移除|删除|Remove|Delete)\s*/i.test(accessibleName(candidateControl) || visibleText(candidateControl))
      ));
      if (peers.length >= 2 && removablePeers.length >= 2 && removablePeers.includes(node)) {
        return { element: node, role: "listitem", normalizedFrom: tag };
      }
    }
    return null;
  }

  function safeNodeDescriptor(node) {
    if (!isElement(node)) return null;
    const attrs = {};
    for (const name of ["role", "aria-label", "aria-labelledby", "aria-checked", "aria-selected", "aria-expanded", "aria-disabled", "type", "name", "placeholder", "data-testid", "data-test-id"]) {
      const value = node.getAttribute(name);
      if (value && !isSensitive(node)) attrs[name] = cleanText(value, 160);
    }
    return {
      tag: node.tagName.toLowerCase(),
      role: node.getAttribute("role") || implicitRole(node),
      accessibleName: isSensitive(node) ? "[REDACTED]" : accessibleName(node),
      text: isSensitive(node) ? "[REDACTED]" : visibleText(node).slice(0, 160),
      attributes: attrs
    };
  }

  function localStructureSnapshot(element) {
    const chain = [];
    let node = element;
    for (let depth = 0; node && depth < 5; depth += 1, node = node.parentElement) {
      const descriptor = safeNodeDescriptor(node);
      if (descriptor) chain.push({ ...descriptor, depth });
    }
    const siblings = element.parentElement ? [...element.parentElement.children]
      .filter(isVisible).slice(0, 12).map(safeNodeDescriptor).filter(Boolean) : [];
    return { targetAndAncestors: chain, visibleSiblings: siblings };
  }

  function componentStateSnapshot(element) {
    const expanded = element.getAttribute("aria-expanded");
    const owner = element.closest?.('[role="group"],[role="region"],[role="dialog"],fieldset,section,form') || element.parentElement || element;
    const selected = [...owner.querySelectorAll('[aria-selected="true"],[aria-checked="true"],input:checked')]
      .filter(isVisible).map((node) => accessibleName(node) || visibleText(node)).filter(Boolean).slice(0, 30);
    const removable = [...owner.querySelectorAll('button,[role="button"]')].filter(isVisible)
      .map((node) => accessibleName(node) || visibleText(node))
      .filter((name) => /^(?:移除|删除|Remove)\s*/i.test(name)).slice(0, 30);
    const listboxes = [...document.querySelectorAll('[role="listbox"],[role="menu"]')].filter(isVisible);
    const selectedCollectionEvidence = [...owner.querySelectorAll('button,[role="button"],[aria-label]')].filter(isVisible).map((control)=>{
      const controlName=accessibleName(control)||visibleText(control);if(!/^(?:移除|删除|Remove|Delete)\s*/i.test(controlName))return null;
      if(/^(?:移除|删除|Remove|Delete)\s*(?:所有|全部|all)/i.test(controlName))return null;
      const itemContainer=collectionItemContainer(control);if(!itemContainer)return null;const item=itemContainer.element;
      const itemName=accessibleName(item)||visibleText(item);
      const quotedValue=controlName.match(/[“"']([^”"']+)[”"']/)?.[1];
      const namedValue=cleanText(quotedValue||controlName.replace(/^(?:移除|删除|Remove|Delete)\s*/i,"").replace(/^[“”"']+|[“”"']+$/g,""),120);
      const semanticItem=Boolean(itemContainer);
      if(!namedValue&&!semanticItem)return null;
      const value=namedValue||cleanText(itemName.replace(controlName,""),120);
      if(!value||/^(?:地理位置|语言|项目|items?)\s*\(\d+\)/i.test(value))return null;
      const scope=item.closest?.('[role="group"],[role="region"],fieldset,section,form')||owner;const scopeName=accessibleName(scope)||cleanText(scope.innerText||"",120);
      const category=/排除|exclude/i.test(itemName)?"exclude":/包括|include/i.test(itemName)?"include":"unclassified";
      return{value,category,item:{role:itemContainer.role,name:itemName,...(itemContainer.normalizedFrom?{normalizedFrom:itemContainer.normalizedFrom,normalizationEvidence:"repeated-custom-members-with-remove-controls"}:{})},removeControl:{role:control.getAttribute("role")||implicitRole(control),name:controlName},scope:{role:scope.getAttribute("role")||implicitRole(scope)||scope.tagName.toLowerCase(),name:scopeName}};
    }).filter(item=>item?.value).filter((item,index,list)=>list.findIndex(other=>`${other.scope?.role}|${other.scope?.name}|${other.category}|${other.value}`===`${item.scope?.role}|${item.scope?.name}|${item.category}|${item.value}`)===index).slice(0,30);
    return {
      expanded: expanded === null ? null : expanded === "true",
      checked: typeof element.checked === "boolean" ? element.checked : null,
      selected: [...new Set(selected)],
      removableControls: [...new Set(removable)],
      overlayOpen: listboxes.length > 0,
      visibleOptionCount: listboxes.reduce((total, box) => total + [...box.querySelectorAll('[role="option"],[role="menuitem"]')].filter(isVisible).length, 0),
      selectedCollectionEvidence,
      controls: [...owner.querySelectorAll('input,select,[role="radio"],[role="checkbox"],[role="switch"],[role="combobox"]')]
        .filter(isVisible).slice(0,60).map((node)=>({
          role: node.getAttribute("role")||implicitRole(node), name: accessibleName(node),
          checked: typeof node.checked==="boolean"?node.checked:node.getAttribute("aria-checked"),
          expanded: node.getAttribute("aria-expanded"), enabled: !Boolean(node.disabled||node.getAttribute("aria-disabled")==="true")
        })),
      conditionalFields: [...owner.querySelectorAll('input,textarea,select,[role="textbox"],[role="combobox"]')]
        .filter(isVisible).slice(0,50).map((node)=>({role:node.getAttribute("role")||implicitRole(node),name:accessibleName(node),enabled:!Boolean(node.disabled||node.getAttribute("aria-disabled")==="true")}))
    };
  }

  function clickTargetScore(element, depth) {
    const tag = element.tagName?.toLowerCase?.() || "";
    const role = (element.getAttribute?.("role") || "").toLowerCase();
    const rect = element.getBoundingClientRect?.();
    const style = getComputedStyle(element);
    let score = Math.max(0, 20 - depth * 2);
    if (["button", "a", "input", "select", "textarea"].includes(tag)) score += 100;
    if (["button", "link", "menuitem", "option", "radio", "checkbox", "switch", "tab"].includes(role)) score += 95;
    if (element.hasAttribute?.("aria-label") || element.hasAttribute?.("title")) score += 75;
    if (element.hasAttribute?.("tabindex")) score += 55;
    if (style.cursor === "pointer") score += 50;
    if (typeof element.onclick === "function") score += 45;
    if (rect && rect.width <= 90 && rect.height <= 90 && element.querySelector?.("svg")) score += 40;
    if (rect && (rect.width > innerWidth * 0.8 || rect.height > innerHeight * 0.8)) score -= 100;
    return score;
  }

  function resolveClickTarget(event) {
    const path = event.composedPath?.().filter(isElement) || [];
    if (!path.length && isElement(event.target)) path.push(event.target);
    const ranked = path.slice(0, 8).map((element, depth) => ({ element, score: clickTargetScore(element, depth) }));
    ranked.sort((a, b) => b.score - a.score);
    return ranked[0]?.score >= 45 ? ranked[0].element : (path[0] || event.target);
  }

  function xpathLiteral(value) {
    if (!value.includes('"')) return `"${value}"`;
    if (!value.includes("'")) return `'${value}'`;
    return `concat(${value.split('"').map((part, index, list) => `${index ? "'\\\"'," : ""}"${part}"${index < list.length - 1 ? "," : ""}`).join("")})`;
  }

  function selectorCandidates(element) {
    const candidates = [];
    const role = element.getAttribute("role") || implicitRole(element);
    const name = accessibleName(element);
    const text = visibleText(element);
    const testId = element.getAttribute("data-testid") || element.getAttribute("data-test-id");
    const id = element.id;

    if (role && name) {
      candidates.push({ type: "semantic", value: `role=${role}; name=${JSON.stringify(name)}` });
      candidates.push({ type: "xpath", value: `//*[@role=${xpathLiteral(role)} and @aria-label=${xpathLiteral(name)}]` });
    }
    if (testId) candidates.push({ type: "css", value: `[data-testid="${cssEscape(testId)}"]` });
    if (id && !/\d{5,}|^[a-f0-9-]{16,}$/i.test(id)) candidates.push({ type: "css", value: `#${cssEscape(id)}` });
    if (text && text.length <= 80) candidates.push({ type: "xpath", value: `//*[normalize-space(.)=${xpathLiteral(text)}]` });

    const tag = element.tagName.toLowerCase();
    const stableAttrs = ["name", "type", "placeholder", "aria-label", "role"]
      .map((attr) => [attr, element.getAttribute(attr)])
      .filter(([, value]) => value && !/\d{6,}/.test(value));
    if (stableAttrs.length) {
      const css = tag + stableAttrs.slice(0, 3).map(([attr, value]) => `[${attr}="${cssEscape(value)}"]`).join("");
      candidates.push({ type: "css", value: css });
    }

    const path = [];
    let node = element;
    while (node && node.nodeType === Node.ELEMENT_NODE && path.length < 5) {
      const nodeTag = node.tagName.toLowerCase();
      const siblings = node.parentElement ? [...node.parentElement.children].filter((child) => child.tagName === node.tagName) : [];
      path.unshift(`${nodeTag}${siblings.length > 1 ? `:nth-of-type(${siblings.indexOf(node) + 1})` : ""}`);
      node = node.parentElement;
    }
    if (path.length) candidates.push({ type: "css-fallback", value: path.join(" > ") });
    return candidates.filter((item, index, list) => list.findIndex((other) => other.value === item.value) === index);
  }

  function candidateMatches(candidate) {
    try {
      if (candidate.type === "css" || candidate.type === "css-fallback") return [...document.querySelectorAll(candidate.value)];
      if (candidate.type === "xpath") {
        const result = document.evaluate(candidate.value, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
        return Array.from({ length: result.snapshotLength }, (_, index) => result.snapshotItem(index));
      }
      if (candidate.type === "semantic") {
        const match = candidate.value.match(/^role=([^;]+); name=(.+)$/);
        if (!match) return [];
        const role = match[1]; const name = JSON.parse(match[2]);
        const nativeByRole = {
          button: "button,input[type=button],input[type=submit]", link: "a[href]",
          textbox: "input:not([type]),input[type=text],input[type=email],input[type=url],input[type=search],textarea",
          combobox: "select,input[role=combobox]", checkbox: "input[type=checkbox]",
          radio: "input[type=radio]", option: '[role="listbox"] *'
        };
        const query = `[role="${cssEscape(role)}"]${nativeByRole[role] ? `,${nativeByRole[role]}` : ""}`;
        return [...document.querySelectorAll(query)].filter((node) => isVisible(node) && (node.getAttribute("role") || implicitRole(node)) === role && accessibleName(node) === name);
      }
    } catch (_) { return []; }
    return [];
  }

  function verifiedLocatorEvidence(element) {
    const evaluated = selectorCandidates(element).map((candidate) => {
      const matches = candidateMatches(candidate);
      return {
        ...candidate,
        verifiedAtRecording: true,
        matchCount: matches.length,
        matchedRecordedTarget: matches.includes(element),
        accepted: matches.length === 1 && matches[0] === element,
        rejectedReason: matches.length === 1 && matches[0] === element ? null : matches.length === 0 ? "no-match" : matches.length > 1 ? "not-unique" : "matched-different-element"
      };
    });
    const scopes = structuralScopeChain(element);
    const targetRole=element.getAttribute("role")||implicitRole(element);const targetName=accessibleName(element);
    const scopedStrategies=semanticScopedStrategies(element);let ancestor=element.parentElement;
    for(let depth=0;ancestor&&depth<12;depth+=1,ancestor=ancestor.parentElement){
      if(!ancestor.matches?.('[role="row"],tr,[role="group"],fieldset,[role="dialog"],[role="listbox"],[role="menu"],[role="region"],form,main,[role="main"]'))continue;
      const scopeRole=ancestor.getAttribute("role")||implicitRole(ancestor)||ancestor.tagName.toLowerCase();const scopeName=accessibleName(ancestor)||cleanText(ancestor.innerText||"",160);
      const matches=targetRole&&targetName?[...ancestor.querySelectorAll('*')].filter(node=>(node.getAttribute("role")||implicitRole(node))===targetRole&&accessibleName(node)===targetName):[];
      scopedStrategies.push({scope:{role:scopeRole,name:scopeName},target:{role:targetRole,name:targetName},matchCount:matches.length,matchedRecordedTarget:matches.includes(element),accepted:matches.length===1&&matches[0]===element,verifiedAtRecording:true});
    }
    return {
      evaluated,
      accepted: evaluated.filter((item) => item.accepted),
      rejected: evaluated.filter((item) => !item.accepted),
      hasUniqueVerifiedLocator: evaluated.some((item) => item.accepted),
      requiresScope: evaluated.some((item) => item.matchedRecordedTarget && item.matchCount > 1),
      scopeChain: scopes,
      scopedStrategies,
      localStructure: localStructureSnapshot(element)
    };
  }

  function observeLocalMutations(element) {
    const root = element.closest?.('[role="dialog"],[role="group"],[role="region"],[role="row"],form,main,[role="main"]') || document.body;
    const changes = [];
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        if (changes.length >= 60) break;
        if (record.type === "attributes") {
          const name = record.attributeName;
          if (!["role", "aria-label", "aria-checked", "aria-selected", "aria-expanded", "aria-disabled", "disabled", "hidden"].includes(name)) continue;
          changes.push({ type: "attribute", attribute: name, target: safeNodeDescriptor(record.target), oldValue: cleanText(record.oldValue || "", 120), newValue: cleanText(record.target.getAttribute(name) || "", 120) });
        } else if (record.type === "childList") {
          const added = [...record.addedNodes].filter(isElement).slice(0, 5).map(safeNodeDescriptor).filter(Boolean);
          const removed = [...record.removedNodes].filter(isElement).slice(0, 5).map(safeNodeDescriptor).filter(Boolean);
          if (added.length || removed.length) changes.push({ type: "childList", parent: safeNodeDescriptor(record.target), added, removed });
        }
      }
    });
    observer.observe(root, { subtree: true, childList: true, attributes: true, attributeOldValue: true });
    let lastChanged=Date.now();
    const originalPush=changes.push.bind(changes);changes.push=(...items)=>{lastChanged=Date.now();return originalPush(...items)};
    return {
      stop: () => { observer.disconnect(); return changes; },
      settle: async (minimumMs, quietMs, maximumMs) => {
        const started=Date.now();
        while(Date.now()-started<maximumMs){
          if(Date.now()-started>=minimumMs&&Date.now()-lastChanged>=quietMs)break;
          await new Promise(resolve=>setTimeout(resolve,150));
        }
        observer.disconnect();return{changes,settledAfterMs:Date.now()-started,quietForMs:Date.now()-lastChanged,timedOut:Date.now()-started>=maximumMs};
      }
    };
  }

  function elementInfo(element) {
    const rect = element.getBoundingClientRect();
    const dialog = element.closest?.('[role="dialog"]');
    const dialogRect = dialog?.getBoundingClientRect();
    return {
      tag: element.tagName.toLowerCase(),
      role: element.getAttribute("role") || implicitRole(element),
      name: inferredControlName(element),
      text: visibleText(element),
      inputType: element.getAttribute("type") || null,
      ariaLabel: cleanText(element.getAttribute("aria-label") || "") || null,
      ariaLabelledBy: cleanText(element.getAttribute("aria-labelledby") || "") || null,
      placeholder: cleanText(element.getAttribute("placeholder") || "") || null,
      contenteditable: element.getAttribute("contenteditable") === "true",
      ariaChecked: element.getAttribute("aria-checked"),
      ariaSelected: element.getAttribute("aria-selected"),
      ariaDisabled: element.getAttribute("aria-disabled"),
      checked: typeof element.checked === "boolean" ? element.checked : null,
      disabled: Boolean(element.disabled || element.getAttribute("aria-disabled") === "true"),
      selectors: selectorCandidates(element),
      rect: { x: Math.round(rect.x), y: Math.round(rect.y), width: Math.round(rect.width), height: Math.round(rect.height) },
      context: {
        scope: scopeIdentity(element),
        row: compactRowContext(element),
        ...(dialogRect ? {
        insideDialog: true,
        dialogRelativeCenter: {
          x: Number(((rect.left + rect.width / 2 - dialogRect.left) / dialogRect.width).toFixed(4)),
          y: Number(((rect.top + rect.height / 2 - dialogRect.top) / dialogRect.height).toFixed(4))
        }
      } : { insideDialog: false })
      }
    };
  }

  function context() {
    const pageUrl = sanitizedUrl(location.href);
    return {
      url: pageUrl.value,
      urlPrivacy: pageUrl.privacy,
      title: document.title,
      frameUrl: pageUrl.value,
      isTopFrame: window.top === window
    };
  }

  function prepareCapture(element) {
    return {
      before: { ...pageStateSnapshot(), component: componentStateSnapshot(element) },
      mutationCapture: observeLocalMutations(element),
      locatorEvidence: verifiedLocatorEvidence(element)
    };
  }

  function record(action, element, details = {}, prepared = null) {
    if (status !== "recording" || !isElement(element)) return;
    const clientEventId = crypto.randomUUID();
    const capture = prepared || prepareCapture(element);
    if (capture.cleanupTimer) clearTimeout(capture.cleanupTimer);
    const { before, mutationCapture, locatorEvidence } = capture;
    chrome.runtime.sendMessage({
      type: "RECORD_STEP",
      step: { action, ...context(), element: elementInfo(element), locatorEvidence, details, clientEventId, observation: { before, after: null, mutations: [] } }
    }, (response) => {
      if (chrome.runtime.lastError) { mutationCapture.stop(); return; }
      if (!response?.ok && !response?.ignored) {
        mutationCapture.stop();
        chrome.runtime.sendMessage({ type: "CLIENT_LOG", level: "error", message: "步骤保存失败", details: response?.error || "未知错误" });
        return;
      }
      if (!response?.step?.id) { mutationCapture.stop(); return; }
      const delay = action === "file-select" ? 1600 : action === "click" ? 500 : 400;
      const maximum = action === "click" ? 12000 : action === "file-select" ? 15000 : 5000;
      void (async () => {
        const settled=await mutationCapture.settle(delay,700,maximum);
        chrome.runtime.sendMessage({
          type: "UPDATE_STEP_OBSERVATION",
          id: response.step.id,
          clientEventId,
          after: { ...pageStateSnapshot(), component: isElement(element) && element.isConnected ? componentStateSnapshot(element) : null },
          mutations: settled.changes,
          stability: {settledAfterMs:settled.settledAfterMs,quietForMs:settled.quietForMs,timedOut:settled.timedOut},
          delayMs: settled.settledAfterMs
        }, () => void chrome.runtime.lastError);
      })();
    });
  }

  function selectionKind(element) {
    const type = (element?.getAttribute?.("type") || "").toLowerCase();
    const role = (element?.getAttribute?.("role") || "").toLowerCase();
    if (["checkbox", "radio"].includes(type)) return type;
    if (["checkbox", "radio", "switch"].includes(role)) return role;
    return null;
  }

  function findByCandidate(candidate) {
    try {
      if (candidate.type === "css" || candidate.type === "css-fallback") {
        return document.querySelector(candidate.value);
      }
      if (candidate.type === "xpath") {
        return document.evaluate(candidate.value, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
      }
      if (candidate.type === "semantic") {
        const match = candidate.value.match(/^role=([^;]+); name=(.+)$/);
        if (!match) return null;
        const role = match[1];
        const name = JSON.parse(match[2]);
        return [...document.querySelectorAll(`[role="${cssEscape(role)}"],button,a,input,select,textarea`)]
          .find((node) => (node.getAttribute("role") || implicitRole(node)) === role && accessibleName(node) === name) || null;
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  function rowContextFallback(step) {
    const row = step.element?.context?.row;
    if (!row?.anchor || !row?.relativeCenter) return null;
    const matches = [...document.querySelectorAll("div,li,tr,[role=row],[role=listitem]")]
      .filter((node) => {
        const rect = node.getBoundingClientRect();
        const text = visibleText(node);
        return rect.width >= 120 && rect.height > 0 && rect.height <= 150 && text && (text === row.anchor || text.includes(row.anchor));
      })
      .sort((a, b) => a.getBoundingClientRect().height - b.getBoundingClientRect().height);
    for (const container of matches) {
      const rect = container.getBoundingClientRect();
      const x = rect.left + rect.width * row.relativeCenter.x;
      const y = rect.top + rect.height * row.relativeCenter.y;
      const hit = document.elementFromPoint(x, y);
      if (!hit || !container.contains(hit)) continue;
      const fakeEvent = { target: hit, composedPath: () => {
        const path = [];
        let node = hit;
        while (node && node !== container.parentElement) { path.push(node); node = node.parentElement; }
        return path;
      } };
      const target = resolveClickTarget(fakeEvent);
      if (target && container.contains(target)) return { element: target, candidate: { type: "row-context", value: row.anchor }, similarity: 100 };
    }
    return null;
  }

  function inlineCloseFallback(step) {
    const recordedName = cleanText(`${step.element?.name || ""} ${step.element?.text || ""}`);
    if (!/关闭|移除|删除|close|remove/i.test(recordedName)) return null;
    const candidates = [];
    for (const control of document.querySelectorAll('button,[role="button"],[aria-label],[title]')) {
      const name = cleanText(`${accessibleName(control)} ${visibleText(control)}`);
      if (!/关闭|移除|删除|close|remove/i.test(name)) continue;
      const controlRect = control.getBoundingClientRect();
      if (!controlRect.width || !controlRect.height || controlRect.width > 70 || controlRect.height > 70) continue;
      let row = control.parentElement;
      for (let depth = 0; row && depth < 7; depth += 1, row = row.parentElement) {
        const rect = row.getBoundingClientRect();
        const text = visibleText(row);
        if (!rect.width || !rect.height || rect.width < 180 || rect.height > 120 || text.length < 1 || text.length > 100) continue;
        const rightSide = controlRect.left + controlRect.width / 2 > rect.left + rect.width * 0.65;
        const hasRowLabel = cleanText(text.replace(name, "")).length > 0;
        if (!rightSide || !hasRowLabel) continue;
        const recordedRect = step.element?.rect;
        const distance = recordedRect ? Math.hypot(controlRect.left - recordedRect.x, controlRect.top - recordedRect.y) : 0;
        const bottomPenalty = controlRect.top > innerHeight - 100 ? 500 : 0;
        candidates.push({ element: control, score: 500 - depth * 25 - distance * 0.15 - bottomPenalty, rowText: text });
        break;
      }
    }
    candidates.sort((a, b) => b.score - a.score);
    const best = candidates[0];
    return best ? { element: best.element, candidate: { type: "inline-close", value: best.rowText }, similarity: 90 } : null;
  }

  function locationRemoveFallback(step) {
    const recordedName = cleanText(`${step.element?.name || ""} ${step.element?.text || ""}`);
    if (!/关闭|移除|删除|close|remove/i.test(recordedName)) return null;
    const xpath = '(//*[@role="region"][.//*[@role="combobox" and @placeholder="搜索地区"]]//*[@role="button"][.//*[normalize-space(.)="移除"] and not(.//*[@role="button"])])[last()]';
    try {
      const element = document.evaluate(xpath, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
      if (!element) return null;
      return { element, candidate: { type: "location-remove", value: xpath }, similarity: 120 };
    } catch (_) {
      return null;
    }
  }

  function targetSimilarity(element, recorded) {
    if (!element || !recorded) return 0;
    let score = 0;
    const role = element.getAttribute("role") || implicitRole(element);
    const name = inferredControlName(element);
    const text = visibleText(element);
    if (recorded.role) score += role === recorded.role ? 45 : -40;
    if (recorded.name) score += name === recorded.name ? 55 : (name && (name.includes(recorded.name) || recorded.name.includes(name)) ? 30 : -35);
    if (recorded.text) score += text === recorded.text ? 40 : (text && (text.includes(recorded.text) || recorded.text.includes(text)) ? 20 : -20);
    if (recorded.tag) score += element.tagName.toLowerCase() === recorded.tag ? 10 : -5;
    const rect = element.getBoundingClientRect();
    if (recorded.rect && rect.width && rect.height) {
      const oldCenterX = recorded.rect.x + recorded.rect.width / 2;
      const oldCenterY = recorded.rect.y + recorded.rect.height / 2;
      const distance = Math.hypot(rect.left + rect.width / 2 - oldCenterX, rect.top + rect.height / 2 - oldCenterY);
      if (distance < 50) score += 25;
      else if (distance > 220 && !recorded.name && !recorded.text && !recorded.role) score -= 60;
      const widthRatio = rect.width / Math.max(1, recorded.rect.width);
      const heightRatio = rect.height / Math.max(1, recorded.rect.height);
      if (widthRatio > 0.5 && widthRatio < 2 && heightRatio > 0.5 && heightRatio < 2) score += 15;
      else if (!recorded.name && !recorded.text && !recorded.role) score -= 35;
    }
    return score;
  }

  function dialogRelativeFallback(step) {
    const relative = step.element?.context?.dialogRelativeCenter;
    if (!step.element?.context?.insideDialog || !relative) return null;
    const dialog = document.querySelector('[role="dialog"]');
    if (!dialog) return null;
    const rect = dialog.getBoundingClientRect();
    const x = rect.left + rect.width * relative.x;
    const y = rect.top + rect.height * relative.y;
    const hit = document.elementFromPoint(x, y);
    if (!hit || !dialog.contains(hit)) return null;
    const fakeEvent = { target: hit, composedPath: () => {
      const path = [];
      let node = hit;
      while (node && node !== document) { path.push(node); node = node.parentElement; }
      return path;
    } };
    const target = resolveClickTarget(fakeEvent);
    return target && dialog.contains(target) ? target : null;
  }

  function fieldContextFallback(step) {
    const recordedName = cleanText(`${step.element?.name || ""} ${step.element?.text || ""}`);
    const rules = [
      { id: "dataset", triggers: ["数据集", "Pixel 像素代码", "选择数据集"], anchors: ["选择数据集", "数据集", "Pixel 像素代码"] },
      { id: "conversion-location", triggers: ["转化发生位置"], anchors: ["转化发生位置"] },
      { id: "call-to-action", triggers: ["行动号召"], anchors: ["行动号召"] }
    ];
    const rule = rules.find((item) => item.triggers.some((text) => recordedName.includes(text)));
    if (!rule) return null;

    const candidates = [];
    for (const anchor of rule.anchors) {
      let iterator;
      try {
        iterator = document.evaluate(`//*[contains(normalize-space(.),${xpathLiteral(anchor)})]`, document, null, XPathResult.ORDERED_NODE_ITERATOR_TYPE, null);
      } catch (_) {
        continue;
      }
      let node;
      let seen = 0;
      while ((node = iterator.iterateNext()) && seen < 80) {
        seen += 1;
        if (!isElement(node)) continue;
        const rect = node.getBoundingClientRect();
        if (!rect.width || !rect.height || rect.width > innerWidth * 0.95 || rect.height > innerHeight * 0.6) continue;
        let container = node;
        for (let depth = 0; container && depth < 6; depth += 1, container = container.parentElement) {
          const controls = [];
          if (container.matches?.('input,select,button,[role="combobox"],[role="button"],[aria-haspopup="listbox"]')) controls.push(container);
          controls.push(...container.querySelectorAll?.('input,select,button,[role="combobox"],[role="button"],[aria-haspopup="listbox"]') || []);
          for (const control of controls) {
            const controlRect = control.getBoundingClientRect();
            if (!controlRect.width || !controlRect.height) continue;
            const distance = step.element?.rect ? Math.hypot(controlRect.left - step.element.rect.x, controlRect.top - step.element.rect.y) : 0;
            const semanticBonus = control.getAttribute("role") === "combobox" || control.getAttribute("aria-haspopup") === "listbox" ? 100 : 0;
            candidates.push({ element: control, score: semanticBonus - distance - depth * 10, anchor, field: rule.id });
          }
          if (candidates.length) break;
        }
      }
    }
    candidates.sort((a, b) => b.score - a.score);
    const best = candidates[0];
    return best ? { element: best.element, candidate: { type: "field-context", value: best.field, anchor: best.anchor }, similarity: 50 } : null;
  }

  function isScrollableElement(element) {
    if (!element || !element.isConnected) return false;
    const style = getComputedStyle(element);
    const vertical = element.scrollHeight > element.clientHeight + 20 && ["auto", "scroll", "overlay"].includes(style.overflowY);
    const horizontal = element.scrollWidth > element.clientWidth + 20 && ["auto", "scroll", "overlay"].includes(style.overflowX);
    return vertical || horizontal;
  }

  function scrollContainerFallback(step) {
    const recordedRect = step.element?.rect;
    const candidates = [];
    if (recordedRect) {
      const x = Math.min(innerWidth - 1, Math.max(0, recordedRect.x + recordedRect.width / 2));
      const y = Math.min(innerHeight - 1, Math.max(0, recordedRect.y + recordedRect.height / 2));
      for (const hit of document.elementsFromPoint(x, y)) {
        let node = hit;
        let depth = 0;
        while (node && node !== document.documentElement && depth < 8) {
          if (isScrollableElement(node)) candidates.push({ element: node, score: 500 - depth * 20, source: "recorded-point" });
          node = node.parentElement;
          depth += 1;
        }
      }
    }
    if (!candidates.length) {
      for (const element of document.querySelectorAll("div,main,section,aside")) {
        if (!isScrollableElement(element)) continue;
        const rect = element.getBoundingClientRect();
        if (!rect.width || !rect.height || rect.bottom <= 0 || rect.top >= innerHeight) continue;
        const distance = recordedRect ? Math.hypot(rect.left - recordedRect.x, rect.top - recordedRect.y) : 0;
        const sizeDifference = recordedRect ? Math.abs(rect.width - recordedRect.width) + Math.abs(rect.height - recordedRect.height) : 0;
        candidates.push({ element, score: 300 - distance - sizeDifference * 0.25, source: "geometry" });
      }
    }
    candidates.sort((a, b) => b.score - a.score);
    const best = candidates[0];
    return best ? { element: best.element, candidate: { type: "scroll-container-fallback", value: best.source }, similarity: 40 } : null;
  }

  function findRecordedElement(step) {
    const locationRemove = locationRemoveFallback(step);
    if (locationRemove) return locationRemove;
    const rowFallback = rowContextFallback(step);
    if (rowFallback && /关闭|移除|删除|close|remove/i.test(cleanText(`${step.element?.name || ""} ${step.element?.text || ""}`))) return rowFallback;
    const inlineClose = inlineCloseFallback(step);
    if (inlineClose) return inlineClose;
    const strongIdentity = Boolean(step.element?.role || step.element?.name || step.element?.text);
    for (const candidate of step.element?.selectors || []) {
      const element = findByCandidate(candidate);
      if (!element) continue;
      const similarity = targetSimilarity(element, step.element);
      const threshold = candidate.type === "css-fallback" ? 35 : (strongIdentity ? 20 : 30);
      if (similarity >= threshold) return { element, candidate, similarity };
    }
    const fieldFallback = fieldContextFallback(step);
    if (fieldFallback) return fieldFallback;
    const fallback = dialogRelativeFallback(step);
    if (fallback && targetSimilarity(fallback, step.element) >= 20) {
      return { element: fallback, candidate: { type: "dialog-relative", value: step.element.context.dialogRelativeCenter }, similarity: targetSimilarity(fallback, step.element) };
    }
    return null;
  }

  function actionability(element) {
    if (!element?.isConnected) return { ok: false, reason: "元素尚未出现" };
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    if (rect.width < 1 || rect.height < 1 || style.display === "none" || style.visibility === "hidden" || Number(style.opacity) === 0) {
      return { ok: false, reason: "元素尚不可见" };
    }
    if (element.disabled || element.getAttribute("aria-disabled") === "true" || element.closest?.('[aria-disabled="true"],fieldset:disabled,[inert]')) {
      return { ok: false, reason: "元素仍处于禁用状态" };
    }
    if (element.getAttribute("aria-busy") === "true" || element.closest?.('[aria-busy="true"]')) {
      return { ok: false, reason: "元素所在区域仍在处理中" };
    }
    if (style.pointerEvents === "none") return { ok: false, reason: "元素暂不接收点击" };
    const centerX = rect.left + rect.width / 2;
    const centerY = rect.top + rect.height / 2;
    if (centerX < 0 || centerY < 0 || centerX >= innerWidth || centerY >= innerHeight) return { ok: false, reason: "元素仍在可视区域外" };
    const hit = document.elementFromPoint(centerX, centerY);
    if (hit && hit !== element && !element.contains(hit) && !hit.contains(element)) return { ok: false, reason: "元素仍被遮罩层覆盖" };
    return { ok: true, reason: "可以操作", rect };
  }

  async function waitForRecordedElement(step, timeoutMs = 60000, progressMeta = {}) {
    const started = Date.now();
    let lastReason = "等待元素出现";
    let previousRect = null;
    let stablePasses = 0;
    let neverFoundSince = Date.now();
    let cachedLocated = null;
    let lastShownReason = "";
    while (Date.now() - started < timeoutMs) {
      if (replayAborted) return { located: null, reason: "用户停止回放", waitedMs: Date.now() - started };
      let located = cachedLocated?.element?.isConnected ? cachedLocated : null;
      if (located && targetSimilarity(located.element, step.element) < 20) located = null;
      if (!located) located = findRecordedElement(step);
      if (located) {
        cachedLocated = located;
        neverFoundSince = null;
        const initialRect = located.element.getBoundingClientRect();
        if (initialRect.bottom <= 0 || initialRect.top >= innerHeight || initialRect.right <= 0 || initialRect.left >= innerWidth) {
          located.element.scrollIntoView({ behavior: "auto", block: "center", inline: "center" });
          lastReason = "正在滚动到目标元素";
          stablePasses = 0;
          previousRect = null;
          if (lastShownReason !== lastReason) {
            showPreviewBadge(`智能等待：${lastReason}`, "error");
            lastShownReason = lastReason;
            reportReplayProgress({ ...progressMeta, status: "running", phase: "智能等待", reason: lastReason, waitedMs: Date.now() - started });
          }
          await new Promise((resolve) => setTimeout(resolve, 350));
          continue;
        }
        const state = actionability(located.element);
        lastReason = state.reason;
        if (state.ok) {
          const rect = state.rect;
          const signature = `${Math.round(rect.x)},${Math.round(rect.y)},${Math.round(rect.width)},${Math.round(rect.height)}`;
          if (signature === previousRect) stablePasses += 1;
          else stablePasses = 1;
          previousRect = signature;
          if (stablePasses >= 2) return { located, reason: "元素已可操作且位置稳定", waitedMs: Date.now() - started };
        } else {
          stablePasses = 0;
          previousRect = null;
        }
      } else {
        lastReason = "尚未找到匹配元素";
        if (!neverFoundSince) neverFoundSince = Date.now();
        if (neverFoundSince && Date.now() - neverFoundSince >= 12000) {
          return { located: null, reason: "连续12秒未找到元素；通常表示回放起点或页面状态不一致", waitedMs: Date.now() - started };
        }
      }
      if (lastShownReason !== lastReason) {
        showPreviewBadge(`智能等待：${lastReason}`, "error");
        lastShownReason = lastReason;
        reportReplayProgress({ ...progressMeta, status: "running", phase: "智能等待", reason: lastReason, waitedMs: Date.now() - started });
      }
      await new Promise((resolve) => setTimeout(resolve, located ? 450 : 700));
    }
    return { located: null, reason: `等待超时：${lastReason}`, waitedMs: Date.now() - started };
  }

  function showPreviewBadge(text, kind = "normal") {
    let badge = document.getElementById("__local_action_recorder_badge");
    if (!badge) {
      badge = document.createElement("div");
      badge.id = "__local_action_recorder_badge";
      Object.assign(badge.style, {
        position: "fixed", top: "16px", left: "50%", transform: "translateX(-50%)",
        zIndex: "2147483647", padding: "10px 16px", borderRadius: "9px",
        color: "#fff", font: "600 14px/1.4 system-ui, sans-serif",
        boxShadow: "0 5px 24px rgba(0,0,0,.28)", pointerEvents: "none"
      });
      document.documentElement.appendChild(badge);
    }
    badge.style.background = kind === "error" ? "#c93342" : kind === "done" ? "#168557" : "#1769e0";
    badge.textContent = text;
    return badge;
  }

  function reportReplayProgress(progress) {
    chrome.runtime.sendMessage({ type: "REPLAY_PROGRESS", progress }, () => void chrome.runtime.lastError);
  }

  async function previewSteps(steps, delay) {
    const oldStatus = status;
    status = "paused";
    let found = 0;
    const missing = [];
    let previous = null;

    for (let index = 0; index < steps.length; index += 1) {
      const step = steps[index];
      if (previous) {
        previous.style.outline = previous.dataset.recorderOldOutline || "";
        previous.style.outlineOffset = previous.dataset.recorderOldOutlineOffset || "";
      }
      const result = findRecordedElement(step);
      const label = `${index + 1}/${steps.length} ${step.action} · ${step.element?.name || step.element?.text || step.element?.tag || "元素"}`;
      if (!result) {
        missing.push({ sequence: step.sequence, action: step.action, target: step.element?.name || step.element?.text || "未知元素" });
        showPreviewBadge(`未找到：${label}`, "error");
        await new Promise((resolve) => setTimeout(resolve, delay));
        continue;
      }
      found += 1;
      const element = result.element;
      element.dataset.recorderOldOutline = element.style.outline;
      element.dataset.recorderOldOutlineOffset = element.style.outlineOffset;
      element.style.outline = "4px solid #ff3b30";
      element.style.outlineOffset = "3px";
      element.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
      showPreviewBadge(label);
      previous = element;
      await new Promise((resolve) => setTimeout(resolve, delay));
    }

    if (previous) {
      previous.style.outline = previous.dataset.recorderOldOutline || "";
      previous.style.outlineOffset = previous.dataset.recorderOldOutlineOffset || "";
    }
    const badge = showPreviewBadge(`验证完成：找到 ${found}/${steps.length} 步`, missing.length ? "error" : "done");
    setTimeout(() => badge.remove(), 3500);
    status = oldStatus;
    return { ok: true, total: steps.length, found, missing };
  }

  function setNativeValue(element, value) {
    if (element.isContentEditable) {
      element.focus();
      element.textContent = value;
      element.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
      return;
    }
    const prototype = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(prototype, "value");
    element.focus();
    if (descriptor?.set) descriptor.set.call(element, value);
    else element.value = value;
    element.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
  }

  function selectedState(element) {
    if (!element) return false;
    if (element.selected === true || element.checked === true) return true;
    const ariaCurrent = element.getAttribute("aria-current");
    if (element.getAttribute("aria-selected") === "true" || element.getAttribute("aria-checked") === "true" || (ariaCurrent && ariaCurrent !== "false")) return true;
    if (["checked", "selected", "active"].includes((element.getAttribute("data-state") || "").toLowerCase())) return true;
    const markedChild = element.querySelector?.('input:checked,[aria-selected="true"],[aria-checked="true"],[aria-current]:not([aria-current="false"]),[data-state="checked"],[data-state="selected"]');
    if (markedChild) return true;
    const markedParent = element.closest?.('[aria-selected="true"],[aria-checked="true"],[aria-current]:not([aria-current="false"]),[data-state="checked"],[data-state="selected"]');
    return Boolean(markedParent);
  }

  async function performStep(step, element) {
    const details = step.details || {};
    if (step.action === "click") {
      if (step.intent === "ensure-selected" || step.intent === "conditional-choice") {
        const selected = selectedState(element);
        if (selected) {
          document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }));
          return { status: "skipped-condition", reason: "目标已经选中" };
        }
      }
      element.focus?.();
      element.click();
      return { status: "executed" };
    }
    if (step.action === "input") {
      if (details.value === "[REDACTED]") return { status: "manual", reason: "敏感输入已遮蔽" };
      if (step.intent === "ensure-selected" && String(element.value ?? element.textContent ?? "") === String(details.value ?? "")) return { status: "skipped-condition", reason: "输入值已经满足" };
      setNativeValue(element, details.value ?? "");
      return { status: "executed" };
    }
    if (step.action === "change") {
      if (details.value === "[REDACTED]") return { status: "manual", reason: "敏感输入已遮蔽" };
      const currentValue = element instanceof HTMLSelectElement ? (element.selectedOptions[0]?.textContent || element.value) : (element.value ?? element.textContent ?? "");
      if (step.intent === "ensure-selected" && [String(details.value ?? ""), String(step.element?.name || "")].filter(Boolean).some((value) => cleanText(currentValue) === cleanText(value))) return { status: "skipped-condition", reason: "当前值已经满足" };
      if (element instanceof HTMLSelectElement) element.value = details.value ?? "";
      else if ("value" in element) setNativeValue(element, details.value ?? "");
      element.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      return { status: "executed" };
    }
    if (step.action === "check") {
      const desired = Boolean(details.checked);
      const current = typeof element.checked === "boolean" ? element.checked : element.getAttribute("aria-checked") === "true";
      if (current !== desired) {
        element.click();
        return { status: "executed" };
      }
      return { status: "skipped-condition", reason: "勾选状态已经满足" };
    }
    if (step.action === "file-select") return { status: "manual", reason: "浏览器不允许恢复本地文件路径" };
    if (step.action === "keydown") {
      const shortcut = details.shortcut || "";
      if (/^(Ctrl|Meta|Alt)\+/i.test(shortcut)) return { status: "manual", reason: `浏览器级快捷键 ${shortcut} 需要人工操作` };
      const key = shortcut.split("+").pop();
      const init = { key, code: key, bubbles: true, composed: true };
      element.focus?.();
      element.dispatchEvent(new KeyboardEvent("keydown", init));
      element.dispatchEvent(new KeyboardEvent("keyup", init));
      return { status: "executed" };
    }
    return { status: "skipped", reason: "暂不支持的动作" };
  }

  async function runSteps(steps, delay) {
    const oldStatus = status;
    status = "paused";
    const results = [];
    const conditionallySkippedIndexes = new Set();
    showPreviewBadge("实际回放将在 3 秒后开始", "error");
    reportReplayProgress({ status: "running", currentIndex: 0, total: steps.length, phase: "3秒倒计时", reason: null, waitedMs: 0 });
    await new Promise((resolve) => setTimeout(resolve, 3000));

    for (let index = 0; index < steps.length; index += 1) {
      if (replayAborted) {
        results.push({ status: "aborted", sequence: steps[index]?.sequence });
        break;
      }
      const step = steps[index];
      const progressMeta = {
        currentIndex: index + 1,
        total: steps.length,
        sequence: step.sequence,
        action: step.action,
        target: step.element?.name || step.element?.text || step.element?.tag || "元素"
      };
      reportReplayProgress({ ...progressMeta, status: "running", phase: "准备执行", reason: null, waitedMs: 0 });
      if (conditionallySkippedIndexes.has(index)) {
        results.push({ status: "skipped-condition", sequence: step.sequence, action: step.action, target: step.element?.name || step.element?.text || "元素", reason: "条件选择组已经满足" });
        continue;
      }

      // “条件选择目标值”标在目标选项上。执行打开下拉框之前，先读取
      // 当前控件显示值；已经是目标值时同时跳过打开和选择。
      if (step.action === "click") {
        let optionIndex = -1;
        for (let lookAhead = index + 1; lookAhead <= Math.min(index + 4, steps.length - 1); lookAhead += 1) {
          if (steps[lookAhead].intent === "conditional-choice") {
            optionIndex = lookAhead;
            break;
          }
          if (!["click", "scroll", "keydown"].includes(steps[lookAhead].action)) break;
        }
        if (optionIndex > index) {
          const opener = findRecordedElement(step);
          const desiredStep = steps[optionIndex];
          const desired = cleanText(desiredStep.details?.value || desiredStep.element?.name || desiredStep.element?.text || "");
          if (opener && desired) {
            const element = opener.element;
            const nativeSelected = element instanceof HTMLSelectElement ? `${element.value} ${element.selectedOptions[0]?.textContent || ""}` : "";
            const selectedText = cleanText(`${nativeSelected} ${element.value || ""} ${element.getAttribute("aria-valuetext") || ""} ${element.getAttribute("aria-label") || ""} ${visibleText(element)}`);
            if (selectedText && (selectedText === desired || selectedText.includes(desired) || desired.includes(selectedText))) {
              for (let skipIndex = index + 1; skipIndex <= optionIndex; skipIndex += 1) conditionallySkippedIndexes.add(skipIndex);
              results.push({ status: "skipped-condition", sequence: step.sequence, action: step.action, target: step.element?.name || step.element?.text || "下拉框", reason: `当前已经是 ${desired}` });
              showPreviewBadge(`条件已满足：当前已经是“${desired}”，跳过打开和选择`, "done");
              await new Promise((resolve) => setTimeout(resolve, Math.min(700, delay)));
              continue;
            }
          }
        }
      }
      if (step.action === "scroll" && step.details?.isWindow) {
        window.scrollTo({ top: step.details.top || 0, left: step.details.left || 0, behavior: "auto" });
        results.push({ status: "executed", sequence: step.sequence, action: "scroll", target: "页面" });
        showPreviewBadge(`正在执行：${index + 1}/${steps.length} 向下滚动页面`, "error");
        await new Promise((resolve) => setTimeout(resolve, delay));
        continue;
      }
      if (step.action === "scroll") {
        const scrollTarget = findRecordedElement(step) || scrollContainerFallback(step);
        if (!scrollTarget) {
          results.push({ status: "skipped", sequence: step.sequence, action: "scroll", target: step.element?.name || step.element?.tag || "滚动容器", reason: "原滚动容器已变化，跳过且不阻断流程" });
          showPreviewBadge("滚动容器已变化，跳过该滚动步骤", "error");
          await new Promise((resolve) => setTimeout(resolve, Math.min(250, delay)));
          continue;
        }
        const targetTop = Number.isFinite(step.details?.top) ? step.details.top : scrollTarget.element.scrollTop + Number(step.details?.deltaTop || 0);
        const targetLeft = Number.isFinite(step.details?.left) ? step.details.left : scrollTarget.element.scrollLeft + Number(step.details?.deltaLeft || 0);
        scrollTarget.element.scrollTo({ top: targetTop || 0, left: targetLeft || 0, behavior: "auto" });
        results.push({ status: "executed", sequence: step.sequence, action: "scroll", target: step.element?.name || step.element?.tag || "滚动容器" });
        reportReplayProgress({ ...progressMeta, status: "running", phase: "已滚动网页区域", reason: scrollTarget.candidate?.type === "scroll-container-fallback" ? "原容器变化，已通过位置和可滚动特征恢复" : null, waitedMs: 0 });
        await new Promise((resolve) => setTimeout(resolve, Math.min(300, delay)));
        continue;
      }
      showPreviewBadge(`正在等待：${index + 1}/${steps.length} ${step.element?.name || step.element?.text || step.element?.tag || "元素"}`, "error");
      const waitResult = await waitForRecordedElement(step, Number(step.waitTimeoutMs || 60000), progressMeta);
      const located = waitResult.located;
      const target = step.element?.name || step.element?.text || step.element?.tag || "元素";
      if (!located) {
        results.push({ status: "missing", sequence: step.sequence, action: step.action, target, reason: waitResult.reason, waitedMs: waitResult.waitedMs });
        reportReplayProgress({ ...progressMeta, status: "running", phase: "等待失败", reason: waitResult.reason, waitedMs: waitResult.waitedMs });
        showPreviewBadge(`等待失败，已跳过：${target} · ${waitResult.reason}`, "error");
        await new Promise((resolve) => setTimeout(resolve, delay));
        continue;
      }
      const element = located.element;
      element.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
      element.style.outline = "4px solid #ff9500";
      element.style.outlineOffset = "3px";
      showPreviewBadge(`正在执行：${index + 1}/${steps.length} ${step.action} · ${target}`, "error");
      await new Promise((resolve) => setTimeout(resolve, Math.min(400, delay)));
      let outcome;
      try {
        if (step.action === "scroll") {
          element.scrollTo({ top: step.details?.top || 0, left: step.details?.left || 0, behavior: "auto" });
          outcome = { status: "executed" };
        } else {
          outcome = await performStep(step, element);
        }
      } catch (error) {
        outcome = { status: "error", reason: String(error) };
      }
      results.push({ ...outcome, sequence: step.sequence, action: step.action, target, waitedMs: waitResult.waitedMs });
      reportReplayProgress({ ...progressMeta, status: "running", phase: outcome.status === "executed" ? "已执行" : outcome.status, reason: outcome.reason || null, waitedMs: waitResult.waitedMs });
      element.style.outline = "";
      element.style.outlineOffset = "";
      if (outcome.status === "manual") showPreviewBadge(`需要人工操作：${outcome.reason}`, "error");
      await new Promise((resolve) => setTimeout(resolve, delay));
    }

    const executed = results.filter((item) => item.status === "executed").length;
    const manual = results.filter((item) => item.status === "manual").length;
    const conditional = results.filter((item) => item.status === "skipped-condition").length;
    const failed = results.filter((item) => ["missing", "error"].includes(item.status)).length;
    const badge = showPreviewBadge(replayAborted ? "实际回放已停止" : `回放完成：执行 ${executed}，条件跳过 ${conditional}，人工 ${manual}，失败 ${failed}`, failed ? "error" : "done");
    setTimeout(() => badge.remove(), 5000);
    status = oldStatus;
    reportReplayProgress({ status: replayAborted ? "aborted" : "finished", currentIndex: steps.length, total: steps.length, phase: replayAborted ? "已停止" : "回放完成" });
    return { ok: !replayAborted, total: steps.length, executed, conditional, manual, failed, aborted: replayAborted, results };
  }

  document.addEventListener("click", (event) => {
    if (!event.isTrusted) return;
    const element = resolveClickTarget(event);
    // 单选框、复选框和开关的一次人工选择通常会连续触发 click、input、change。
    // 统一交给 change 监听器记录为一条语义化的 check 步骤。
    if (selectionKind(element)) {
      pendingSelections.get(element)?.mutationCapture?.stop();
      const prepared = prepareCapture(element);
      prepared.cleanupTimer = setTimeout(() => {
        prepared.mutationCapture.stop();
        if (pendingSelections.get(element) === prepared) pendingSelections.delete(element);
      }, 15000);
      pendingSelections.set(element, prepared);
      return;
    }
    record("click", element, { button: event.button });
  }, true);

  document.addEventListener("change", (event) => {
    if (!event.isTrusted) return;
    const element = event.target;
    if (!isElement(element)) return;
    const type = (element.getAttribute("type") || "").toLowerCase();
    if (type === "file") {
      record("file-select", element, { files: [...(element.files || [])].map((file) => ({ name: file.name, size: file.size, type: file.type })) });
      return;
    }
    if (selectionKind(element)) {
      const prepared = pendingSelections.get(element) || null;
      pendingSelections.delete(element);
      record("check", element, { checked: Boolean(element.checked ?? element.getAttribute("aria-checked") === "true") }, prepared);
      return;
    }
    const value = isSensitive(element) ? "[REDACTED]" : String(element.value ?? element.textContent ?? "");
    record("change", element, { value });
  }, true);

  document.addEventListener("input", (event) => {
    if (!event.isTrusted) return;
    const element = event.target;
    if (!isElement(element)) return;
    if (selectionKind(element)) return;
    clearTimeout(lastInput.get(element));
    const timer = setTimeout(() => {
      const value = isSensitive(element) ? "[REDACTED]" : String(element.value ?? element.textContent ?? "");
      record("input", element, { value });
    }, 500);
    lastInput.set(element, timer);
  }, true);

  document.addEventListener("keydown", (event) => {
    if (!event.isTrusted) return;
    const keys = [event.ctrlKey && "Ctrl", event.altKey && "Alt", event.shiftKey && "Shift", event.metaKey && "Meta", event.key].filter(Boolean);
    const shortcut = keys.join("+");
    const meaningful = event.ctrlKey || event.altKey || event.metaKey || ["Enter", "Escape", "Tab", "ArrowDown", "ArrowUp"].includes(event.key);
    if (meaningful) record("keydown", event.target, { shortcut });
  }, true);

  document.addEventListener("scroll", (event) => {
    const element = event.target === document ? document.scrollingElement : event.target;
    if (!isElement(element)) return;
    clearTimeout(scrollTimers.get(element));
    const timer = setTimeout(() => {
      const isWindow = element === document.scrollingElement;
      record("scroll", element, {
        isWindow,
        top: Math.round(isWindow ? window.scrollY : element.scrollTop),
        left: Math.round(isWindow ? window.scrollX : element.scrollLeft)
      });
    }, 350);
    scrollTimers.set(element, timer);
  }, true);
})();
