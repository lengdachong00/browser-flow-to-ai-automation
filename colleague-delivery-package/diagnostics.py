import json
import re
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit


SENSITIVE_KEY = re.compile(
    r"password|passwd|secret|token|cookie|authorization|profile|account|business|campaign|adset|ad_id|cdp_url",
    re.I,
)
LONG_NUMBER = re.compile(r"(?<!\d)\d{8,}(?!\d)")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize_text(value: Any, limit: int = 4000) -> str:
    text = str(value or "")
    text = LONG_NUMBER.sub("[REDACTED_ID]", text)
    return text[:limit]


def sanitize_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except Exception:
        return sanitize_text(value, 500).split("?", 1)[0].split("#", 1)[0]


def sanitize_config(config: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in config.items():
        if SENSITIVE_KEY.search(key):
            result[key] = "[REDACTED]"
        elif key.endswith("_url"):
            result[key] = sanitize_url(str(value))
        elif "folder" in key or "path" in key:
            result[key] = Path(str(value)).name if value else ""
        elif isinstance(value, (str, int, float, bool)) or value is None:
            result[key] = sanitize_text(value, 300) if isinstance(value, str) else value
        else:
            result[key] = "[OMITTED]"
    return result


class DiagnosticRecorder:
    """Collects a portable, privacy-conscious failure bundle for any AI or developer."""

    def __init__(self, root: Path, config: dict[str, Any]) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.directory = root / stamp
        self.config = sanitize_config(config)
        self.current_step = {"id": "startup", "goal": "启动并连接浏览器", "startedAt": utc_now()}
        self.steps: list[dict[str, Any]] = [dict(self.current_step)]
        self.console: list[dict[str, Any]] = []
        self.network_errors: list[dict[str, Any]] = []

    def attach(self, page: Any) -> None:
        page.on("console", self._on_console)
        page.on("pageerror", self._on_page_error)
        page.on("requestfailed", self._on_request_failed)

    def step(self, step_id: str, goal: str, *, safe_to_retry: bool = True) -> None:
        self.current_step = {
            "id": step_id,
            "goal": goal,
            "safeToRetry": safe_to_retry,
            "startedAt": utc_now(),
        }
        self.steps.append(dict(self.current_step))

    async def evidence(
        self,
        page: Any,
        phase: str,
        *,
        locator: Any = None,
        locator_description: str = "",
        authoritative_state: dict[str, Any] | None = None,
        expected_state: dict[str, Any] | None = None,
        result: str = "observed",
    ) -> dict[str, Any]:
        """Record why a state-machine step passed or failed, plus optional screenshot evidence."""
        self.directory.mkdir(parents=True, exist_ok=True)
        screenshots = self.directory / "screenshots"
        screenshots.mkdir(exist_ok=True)
        resolved_count = None
        if locator is not None:
            try:
                resolved_count = await locator.count()
            except Exception:
                resolved_count = None
        state = await self._page_state(page)
        entry = {
            "time": utc_now(),
            "stepId": self.current_step.get("id"),
            "goal": self.current_step.get("goal"),
            "phase": phase,
            "locator": sanitize_text(locator_description, 2000),
            "resolvedCount": resolved_count,
            "expectedState": expected_state or {},
            "authoritativeState": authoritative_state or {},
            "pageState": state,
            "result": result,
        }
        expected = expected_state or {}
        actual = authoritative_state or {}
        if result == "failed" and expected and all(actual.get(key) == value for key, value in expected.items()):
            entry["diagnosticHint"] = "authoritative-state-satisfied-but-script-failed: validation rule may be wrong or too strict"
        self.steps.append(entry)
        safe_phase = re.sub(r"[^a-zA-Z0-9_-]+", "-", phase).strip("-") or "evidence"
        safe_step = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(self.current_step.get("id", "step"))).strip("-") or "step"
        await self._best_effort_screenshot(
            page, screenshots / f"{len(self.steps):03d}-{safe_step}-{safe_phase}.png", full_page=False
        )
        return entry

    def _on_console(self, message: Any) -> None:
        if message.type in {"error", "warning"}:
            self.console.append({"time": utc_now(), "type": message.type, "text": sanitize_text(message.text)})
            self.console = self.console[-200:]

    def _on_page_error(self, error: Any) -> None:
        self.console.append({"time": utc_now(), "type": "pageerror", "text": sanitize_text(error)})
        self.console = self.console[-200:]

    def _on_request_failed(self, request: Any) -> None:
        self.network_errors.append({
            "time": utc_now(),
            "method": request.method,
            "url": sanitize_url(request.url),
            "failure": sanitize_text(request.failure, 1000),
        })
        self.network_errors = self.network_errors[-200:]

    async def write_failure(self, page: Any, error: BaseException) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        screenshots = self.directory / "screenshots"
        screenshots.mkdir(exist_ok=True)

        page_state = await self._page_state(page)
        await self._best_effort_screenshot(page, screenshots / "failure-full-page.png", full_page=True)
        await self._best_effort_screenshot(page, screenshots / "failure-viewport.png", full_page=False)
        aria = await self._aria_snapshot(page)

        error_data = {
            "capturedAt": utc_now(),
            "type": type(error).__name__,
            "message": sanitize_text(error, 8000),
            "step": self.current_step,
            "safeToRetry": self.current_step.get("safeToRetry", False),
            "traceback": sanitize_text("".join(traceback.format_exception(error)), 30000),
        }
        run_data = {
            "schema": "portable-browser-diagnostic",
            "version": 2,
            "python": sys.version,
            "config": self.config,
            "page": page_state,
        }
        self._write_json("error.json", error_data)
        self._write_json("run.json", run_data)
        self._write_json("page-state.json", page_state)
        self._write_json("console.json", self.console)
        self._write_json("network-errors.json", self.network_errors)
        (self.directory / "steps.jsonl").write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in self.steps), encoding="utf-8"
        )
        (self.directory / "accessibility.txt").write_text(aria, encoding="utf-8")
        (self.directory / "README.md").write_text(self._readme(error_data, page_state), encoding="utf-8")
        return self.directory

    async def _page_state(self, page: Any) -> dict[str, Any]:
        fallback = {"url": sanitize_url(getattr(page, "url", "")), "captureError": None}
        try:
            state = await page.evaluate("""
                () => {
                  const visible = el => {
                    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
                  };
                  const text = el => (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                  const dialogs = [...document.querySelectorAll('[role="dialog"],[role="alertdialog"]')].filter(visible);
                  const scope = dialogs.at(-1) || document.body;
                  return {
                    title: document.title,
                    dialogDepth: dialogs.length,
                    headings: [...scope.querySelectorAll('h1,h2,h3,[role="heading"]')].filter(visible).map(text).filter(Boolean).slice(0, 20),
                    buttons: [...scope.querySelectorAll('button,[role="button"]')].filter(visible).map(el => ({name: el.getAttribute('aria-label') || text(el), enabled: el.getAttribute('aria-disabled') !== 'true' && !el.disabled})).filter(x => x.name).slice(0, 60),
                    fields: [...scope.querySelectorAll('input,textarea,select,[role="textbox"],[role="combobox"],[contenteditable="true"]')].filter(visible).map(el => ({role: el.getAttribute('role'), name: el.getAttribute('aria-label') || el.getAttribute('placeholder') || '', enabled: el.getAttribute('aria-disabled') !== 'true' && !el.disabled})).slice(0, 50),
                    visibleText: text(scope).slice(0, 6000)
                  };
                }
            """)
            state["url"] = sanitize_url(page.url)
            state["title"] = sanitize_text(state.get("title"), 500)
            state["visibleText"] = sanitize_text(state.get("visibleText"), 6000)
            for group in ("headings", "buttons", "fields"):
                state[group] = json.loads(sanitize_text(json.dumps(state.get(group, []), ensure_ascii=False), 12000))
            return state
        except Exception as exc:
            fallback["captureError"] = sanitize_text(exc, 1000)
            return fallback

    async def _aria_snapshot(self, page: Any) -> str:
        try:
            snapshot = await page.locator("body").aria_snapshot(timeout=5000)
            return sanitize_text(snapshot, 30000)
        except Exception as exc:
            return f"Accessibility snapshot unavailable: {sanitize_text(exc, 1000)}\n"

    async def _best_effort_screenshot(self, page: Any, path: Path, *, full_page: bool) -> None:
        try:
            await page.screenshot(path=str(path), full_page=full_page, timeout=15000)
        except Exception:
            pass

    def _write_json(self, name: str, value: Any) -> None:
        (self.directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

    def _readme(self, error: dict[str, Any], page_state: dict[str, Any]) -> str:
        step = error["step"]
        return f"""# 浏览器自动化诊断包

此目录使用开放的 JSON、JSONL、Markdown、文本和 PNG 格式，可交给任意 AI 或开发者分析。

## 失败摘要

- 当前步骤：`{step.get('id')}` — {step.get('goal')}
- 异常类型：`{error['type']}`
- 异常信息：{error['message']}
- 当前页面：{page_state.get('url', '')}
- 当前弹窗层级：{page_state.get('dialogDepth', '未知')}
- 是否可直接重试：{error['safeToRetry']}

## 建议给 AI 的指令

请先读取 `error.json`、`run.json`、`page-state.json` 和 `steps.jsonl`，结合截图、accessibility、控制台和网络错误判断根因。修改脚本时不要改变业务配置，不要绕过登录验证、权限、政策或平台安全机制。先验证失败步骤，再验证前后相邻步骤；涉及创建、发布、预算或删除时不要自动重试。

## 隐私说明

诊断不会保存 Cookie、请求头、响应正文、密码或完整 DOM。URL 查询参数和长数字标识会被移除或替换。截图仍可能包含广告账户及业务信息，分享前请人工检查。
"""
