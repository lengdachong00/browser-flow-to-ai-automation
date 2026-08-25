const DEFAULT_STATE = {
  status: "idle",
  sessionId: null,
  startedAt: null,
  steps: [],
  rawSteps: [],
  sequence: 0,
  metadata: { flowName: "", stageNote: "" },
  cleanup: { rawCount: 0, cleanCount: 0, removed: [] },
  logs: [],
  replay: { status: "idle", currentIndex: 0, total: 0, action: null, target: null, phase: null, reason: null, waitedMs: 0 }
};

let recordMutationQueue = Promise.resolve();

function enqueueRecordMutation(task) {
  const result = recordMutationQueue.then(task, task);
  recordMutationQueue = result.catch(() => null);
  return result;
}

function pageIdentity(url) {
  try {
    const parsed = new URL(url);
    return `${parsed.origin}${parsed.pathname}`.replace(/\/$/, "");
  } catch (_) {
    return String(url || "").split("?")[0].replace(/\/$/, "");
  }
}

function genericTarget(step) {
  const target = String(step?.element?.name || step?.element?.text || step?.element?.tag || "").trim().toLowerCase();
  return ["button", "div", "span", "svg", "path", "generic", "元素"].includes(target);
}

function normalizedState(state) {
  const merged = { ...DEFAULT_STATE, ...(state || {}) };
  merged.metadata = { ...DEFAULT_STATE.metadata, ...(state?.metadata || {}) };
  merged.rawSteps = Array.isArray(state?.rawSteps) ? state.rawSteps : [...(state?.steps || [])];
  merged.steps = Array.isArray(state?.steps) ? state.steps : [];
  merged.cleanup = { ...DEFAULT_STATE.cleanup, ...(state?.cleanup || {}), rawCount: merged.rawSteps.length, cleanCount: merged.steps.length };
  return merged;
}

function targetKey(step) {
  const best = step?.element?.selectors?.find((item) => ["semantic", "css", "xpath"].includes(item.type));
  return best?.value || [step?.element?.role, step?.element?.name, step?.element?.tag].filter(Boolean).join("|");
}

function timeDelta(a, b) {
  return Math.abs(new Date(a?.recordedAt || 0).getTime() - new Date(b?.recordedAt || 0).getTime());
}

function captureAssessment(step) {
  if (step.action === "business") return { confidence: "high", flags: [] };
  const role = String(step.element?.role || "").toLowerCase();
  const tag = String(step.element?.tag || "").toLowerCase();
  const name = String(step.element?.name || step.element?.text || "").trim();
  const interactiveRoles = ["button", "link", "menuitem", "option", "radio", "checkbox", "switch", "tab", "textbox", "combobox", "gridcell", "rowheader"];
  const flags = [];
  if (step.action === "click" && role === "tooltip") flags.push("tooltip-click");
  if (step.action === "click" && ["div", "span"].includes(tag) && !interactiveRoles.includes(role) && name.length > 150) flags.push("large-container-click");
  if (step.action === "click" && genericTarget(step) && !role) flags.push("generic-click");
  if (step.action === "keydown" && /(?:Ctrl|Control)\+(?:Ctrl|Control)$/i.test(step.details?.shortcut || "")) flags.push("modifier-only");
  const confidence = flags.some((item) => ["tooltip-click", "large-container-click", "modifier-only"].includes(item)) ? "low" : (flags.length ? "medium" : "high");
  return { confidence, flags };
}

function defaultIntent(step) {
  if (step.action === "check") return "ensure-selected";
  if (step.action === "file-select") return "upload-file";
  if (step.action === "scroll") return "navigation-scroll";
  return "always";
}

function cleanCapturedSteps(rawSteps) {
  const cleaned = [];
  const removed = [];
  for (const original of rawSteps || []) {
    const assessment = captureAssessment(original);
    const step = { ...original, intent: original.intent || defaultIntent(original), capture: assessment };
    if (assessment.confidence === "low") {
      removed.push({ sequence: step.sequence, reason: assessment.flags.join(","), target: step.element?.name || step.element?.tag });
      continue;
    }
    const key = targetKey(step);
    const previous = cleaned[cleaned.length - 1];
    if (["input", "change"].includes(step.action)) {
      while (cleaned.length) {
        const tail = cleaned[cleaned.length - 1];
        if (targetKey(tail) !== key || timeDelta(tail, step) > 10000 || !["click", "input", "change"].includes(tail.action)) break;
        removed.push({ sequence: tail.sequence, reason: "输入框点击/中间值已合并", target: tail.element?.name || tail.element?.tag });
        cleaned.pop();
      }
      cleaned.push({ ...step, action: "input", details: { ...step.details, value: step.details?.value ?? "" } });
      continue;
    }
    if (step.action === "scroll" && previous?.action === "scroll" && targetKey(previous) === key && timeDelta(previous, step) <= 2500) {
      removed.push({ sequence: previous.sequence, reason: "连续滚动已合并", target: previous.element?.name || previous.element?.tag });
      cleaned[cleaned.length - 1] = step;
      continue;
    }
    if (step.action === "click" && previous?.action === "click" && targetKey(previous) === key && timeDelta(previous, step) <= 350) {
      removed.push({ sequence: step.sequence, reason: "重复点击已合并", target: step.element?.name || step.element?.tag });
      continue;
    }
    cleaned.push(step);
  }
  return { steps: cleaned, removed, rawCount: (rawSteps || []).length, cleanCount: cleaned.length };
}

function prepareReplaySteps(steps) {
  const prepared = [];
  const removed = [];
  for (const step of steps) {
    const previous = prepared[prepared.length - 1];
    const delta = previous ? Math.abs(new Date(step.recordedAt).getTime() - new Date(previous.recordedAt).getTime()) : Infinity;
    const duplicateClick = previous && previous.action === "click" && step.action === "click" && previous.frameId === step.frameId && delta <= 120;
    if (duplicateClick && genericTarget(step) && !genericTarget(previous)) {
      removed.push({ sequence: step.sequence, reason: "紧随有名称点击后的通用元素伪点击", target: step.element?.name || step.element?.text || step.element?.tag });
      continue;
    }
    if (duplicateClick && genericTarget(previous) && !genericTarget(step)) {
      removed.push({ sequence: previous.sequence, reason: "被同一时刻更明确的点击替代", target: previous.element?.name || previous.element?.text || previous.element?.tag });
      prepared[prepared.length - 1] = step;
      continue;
    }
    prepared.push(step);
  }
  return { steps: prepared, removed };
}

async function getState() {
  const { recorderState } = await chrome.storage.local.get("recorderState");
  return normalizedState(recorderState);
}

async function setState(next) {
  await chrome.storage.local.set({ recorderState: next });
  return next;
}

function logEntry(level, source, message, details = null) {
  return {
    time: new Date().toISOString(),
    level,
    source,
    message,
    details
  };
}

async function appendLog(level, source, message, details = null) {
  const state = await getState();
  const logs = [...(state.logs || []), logEntry(level, source, message, details)].slice(-300);
  await setState({ ...state, logs });
}

async function ensureRecorderInActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id || !/^https?:/i.test(tab.url || "")) {
    throw new Error("当前标签页不是可录制的 http/https 网页");
  }
  try {
    const pong = await chrome.tabs.sendMessage(tab.id, { type: "RECORDER_PING" });
    if (pong?.ok) {
      await appendLog("info", "background", "当前标签页已连接录制程序", { tabId: tab.id, url: tab.url });
      return tab;
    }
  } catch (_) {
    await appendLog("warn", "background", "当前标签页尚未注入，准备自动注入", { tabId: tab.id, url: tab.url });
  }
  await chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, files: ["content.js"] });
  await appendLog("info", "background", "已自动注入当前标签页", { tabId: tab.id, url: tab.url });
  return tab;
}

async function broadcast(message) {
  const tabs = await chrome.tabs.query({});
  await Promise.allSettled(
    tabs.map((tab) => tab.id ? chrome.tabs.sendMessage(tab.id, message) : null)
  );
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    const state = await getState();

    if (message.type === "GET_STATE") {
      sendResponse({ ok: true, state });
      return;
    }

    if (message.type === "START_RECORDING") {
      const next = {
        ...DEFAULT_STATE,
        status: "recording",
        metadata: { ...DEFAULT_STATE.metadata, ...state.metadata },
        sessionId: crypto.randomUUID(),
        startedAt: new Date().toISOString(),
        logs: [logEntry("info", "background", "开始新记录")]
      };
      await setState(next);
      try {
        const tab = await ensureRecorderInActiveTab();
        await appendLog("info", "background", "录制已绑定到当前标签页", { tabId: tab.id, title: tab.title, url: tab.url });
      } catch (error) {
        await appendLog("error", "background", "自动注入失败", String(error));
      }
      await broadcast({ type: "RECORDER_STATUS", status: "recording" });
      sendResponse({ ok: true, state: await getState() });
      return;
    }

    if (message.type === "SET_STATUS") {
      const next = { ...state, status: message.status };
      await setState(next);
      await appendLog("info", "background", `录制状态切换为 ${message.status}`);
      await broadcast({ type: "RECORDER_STATUS", status: message.status });
      sendResponse({ ok: true, state: await getState() });
      return;
    }

    if (message.type === "CONTENT_READY") {
      await appendLog("info", "content", "网页录制程序已就绪", {
        tabId: sender.tab?.id ?? null,
        frameId: sender.frameId ?? 0,
        url: message.url
      });
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "CLIENT_LOG") {
      await appendLog(message.level || "info", "content", message.message, message.details || null);
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "REPLAY_PROGRESS") {
      const freshState = await getState();
      await setState({ ...freshState, replay: { ...(freshState.replay || {}), ...message.progress, updatedAt: new Date().toISOString() } });
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "CLEAR_RECORDING") {
      const next = { ...DEFAULT_STATE };
      await setState(next);
      await broadcast({ type: "RECORDER_STATUS", status: "idle" });
      sendResponse({ ok: true, state: next });
      return;
    }

    if (message.type === "UPDATE_METADATA") {
      const next = { ...state, metadata: { ...state.metadata, ...message.patch } };
      await setState(next);
      sendResponse({ ok: true, state: next });
      return;
    }

    if (message.type === "CLEAN_RECORDING") {
      const result = cleanCapturedSteps(state.rawSteps.length ? state.rawSteps : state.steps);
      const next = { ...state, steps: result.steps, cleanup: result };
      await setState(next);
      await appendLog("info", "collector", "智能整理完成", { raw: result.rawCount, clean: result.cleanCount, removed: result.removed.length });
      sendResponse({ ok: true, state: await getState(), cleanup: result });
      return;
    }

    if (message.type === "ADD_BUSINESS_STEP") {
      const sequence = state.sequence + 1;
      const step = {
        id: `${state.sessionId || "manual"}-${sequence}`,
        sequence,
        action: "business",
        intent: message.intent || "checkpoint",
        note: message.note || "",
        element: { tag: "business-node", role: null, name: message.note || message.intent || "业务节点", text: "", selectors: [] },
        details: {},
        capture: { confidence: "high", flags: [] },
        recordedAt: new Date().toISOString(),
        url: message.url || ""
      };
      const next = { ...state, sequence, steps: [...state.steps, step], rawSteps: [...state.rawSteps, step] };
      await setState(next);
      sendResponse({ ok: true, state: next });
      return;
    }

    if (message.type === "MOVE_STEP") {
      const steps = [...state.steps];
      const index = steps.findIndex((step) => step.id === message.id);
      const nextIndex = index + Number(message.direction || 0);
      if (index >= 0 && nextIndex >= 0 && nextIndex < steps.length) {
        [steps[index], steps[nextIndex]] = [steps[nextIndex], steps[index]];
      }
      const next = { ...state, steps };
      await setState(next);
      sendResponse({ ok: true, state: next });
      return;
    }

    if (message.type === "DELETE_STEP") {
      const steps = state.steps.filter((step) => step.id !== message.id);
      const rawSteps = state.rawSteps.filter((step) => step.id !== message.id);
      const next = { ...state, steps, rawSteps, cleanup: { ...state.cleanup, rawCount: rawSteps.length, cleanCount: steps.length } };
      await setState(next);
      sendResponse({ ok: true, state: next });
      return;
    }

    if (message.type === "UPDATE_STEP") {
      const steps = state.steps.map((step) => step.id === message.id ? { ...step, ...message.patch } : step);
      const rawSteps = state.rawSteps.map((step) => step.id === message.id ? { ...step, ...message.patch } : step);
      const next = { ...state, steps, rawSteps };
      await setState(next);
      await appendLog("info", "background", "已更新步骤意图", { id: message.id, patch: message.patch });
      sendResponse({ ok: true, state: await getState() });
      return;
    }

    if (message.type === "UPDATE_STEP_OBSERVATION") {
      await enqueueRecordMutation(async () => {
        const freshState = await getState();
        const applyObservation = (step) => step.id === message.id && (!message.clientEventId || step.clientEventId === message.clientEventId)
          ? { ...step, observation: { ...(step.observation || {}), after: message.after || null, mutations: message.mutations || [], stability: message.stability || null, delayMs: message.delayMs || 0 } }
          : step;
        await setState({
          ...freshState,
          steps: freshState.steps.map(applyObservation),
          rawSteps: freshState.rawSteps.map(applyObservation)
        });
      });
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "PREVIEW_RECORDING") {
      if (!state.steps.length) {
        sendResponse({ ok: false, error: "没有可验证的步骤" });
        return;
      }
      const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!activeTab?.id || !/^https?:/i.test(activeTab.url || "")) {
        sendResponse({ ok: false, error: "请先打开要验证的普通网页" });
        return;
      }
      const result = await chrome.tabs.sendMessage(activeTab.id, {
        type: "PREVIEW_STEPS",
        steps: state.steps,
        delay: message.delay || 900
      });
      sendResponse({ ok: true, result });
      return;
    }

    if (message.type === "RUN_RECORDING") {
      if (!state.steps.length) {
        sendResponse({ ok: false, error: "没有可执行的步骤" });
        return;
      }
      const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!activeTab?.id || !/^https?:/i.test(activeTab.url || "")) {
        sendResponse({ ok: false, error: "请先打开要回放的普通网页" });
        return;
      }
      const prepared = prepareReplaySteps(state.steps);
      const replaySteps = prepared.steps;
      {
        const freshState = await getState();
        await setState({ ...freshState, replay: { status: "running", currentIndex: 0, total: replaySteps.length, action: null, target: null, phase: "准备开始", reason: null, waitedMs: 0 } });
      }
      if (prepared.removed.length) await appendLog("warn", "replay", "已自动清理重复伪点击", prepared.removed);
      const startUrl = replaySteps[0]?.url;
      if (startUrl && pageIdentity(activeTab.url) !== pageIdentity(startUrl)) {
        let preflight = null;
        try {
          preflight = await chrome.tabs.sendMessage(activeTab.id, { type: "CHECK_REPLAY_START", step: replaySteps[0] });
        } catch (error) {
          await appendLog("warn", "replay", "网址不同且起点元素预检失败", { error: String(error) });
        }
        if (!preflight?.found) {
          const firstTarget = replaySteps[0]?.element?.name || replaySteps[0]?.element?.text || replaySteps[0]?.element?.tag || "第一个元素";
          const error = `当前页面未找到录制第1步“${firstTarget}”。请返回包含该元素的起始页面；录制网址仅供参考：${startUrl}`;
          await appendLog("error", "replay", "网址不同且未找到第1步目标，已阻止执行", { currentUrl: activeTab.url, expectedUrl: startUrl, firstTarget, preflight });
          sendResponse({ ok: false, error, currentUrl: activeTab.url, expectedUrl: startUrl, preflight });
          return;
        }
        await appendLog("warn", "replay", "网址虽然不同，但已找到第1步目标，允许回放", { currentUrl: activeTab.url, recordedUrl: startUrl, preflight });
      }
      await appendLog("warn", "replay", "开始实际自动回放", { tabId: activeTab.id, originalSteps: state.steps.length, replaySteps: replaySteps.length, currentUrl: activeTab.url, expectedUrl: startUrl });
      const result = await chrome.tabs.sendMessage(activeTab.id, {
        type: "RUN_STEPS",
        steps: replaySteps,
        delay: message.delay || 350
      });
      {
        const freshState = await getState();
        await setState({ ...freshState, replay: { ...(freshState.replay || {}), status: result?.aborted ? "aborted" : "finished", phase: result?.aborted ? "已停止" : "回放完成", result } });
      }
      await appendLog(result?.ok ? "info" : "error", "replay", "实际回放结束", result);
      sendResponse({ ok: true, result });
      return;
    }

    if (message.type === "STOP_REPLAY") {
      const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (activeTab?.id) await chrome.tabs.sendMessage(activeTab.id, { type: "ABORT_REPLAY" }).catch(() => null);
      {
        const freshState = await getState();
        await setState({ ...freshState, replay: { ...(freshState.replay || {}), status: "stopping", phase: "正在停止" } });
      }
      await appendLog("warn", "replay", "用户请求停止实际回放");
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "RECORD_STEP") {
      const saved = await enqueueRecordMutation(async () => {
        const freshState = await getState();
        if (freshState.status !== "recording") return { ignored: true };
        const sequence = freshState.sequence + 1;
        const step = {
          ...message.step,
          id: `${freshState.sessionId}-${sequence}`,
          sequence,
          tabId: sender.tab?.id ?? null,
          frameId: sender.frameId ?? 0,
          recordedAt: new Date().toISOString()
        };
        const rawSteps = [...freshState.rawSteps, step];
        const cleaned = cleanCapturedSteps(rawSteps);
        await setState({ ...freshState, sequence, rawSteps, steps: cleaned.steps, cleanup: cleaned });
        await appendLog("debug", "background", `已保存步骤 ${sequence}: ${step.action}`, {
          target: step.element?.name || step.element?.text || step.element?.tag,
          tabId: step.tabId,
          frameId: step.frameId
        });
        return { step, cleanup: cleaned };
      });
      if (saved.ignored) sendResponse({ ok: false, ignored: true });
      else sendResponse({ ok: true, step: saved.step });
      return;
    }

    sendResponse({ ok: false, error: "Unknown message" });
  })().catch(async (error) => {
    try { await appendLog("error", "background", "消息处理失败", String(error)); } catch (_) {}
    sendResponse({ ok: false, error: String(error) });
  });
  return true;
});
