import json
import re
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


LONG_NUMBER = re.compile(r"(?<!\d)\d{8,}(?!\d)")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def clean(value, limit=6000) -> str:
    return LONG_NUMBER.sub("[REDACTED_ID]", str(value or ""))[:limit]


def clean_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except Exception:
        return clean(value, 500).split("?", 1)[0]


class DiagnosticRecorder:
    def __init__(self, root: Path, config: dict) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.directory = root / stamp
        self.config = {
            key: ("[REDACTED]" if key in {"cdp_url"} else clean_url(str(value)) if key.endswith("_url") else clean(value, 300))
            for key, value in config.items()
        }
        self.current_step = {"id": "startup", "goal": "启动并连接浏览器", "startedAt": now()}
        self.steps = [dict(self.current_step)]
        self.console = []
        self.network_errors = []

    def attach(self, page) -> None:
        page.on("console", lambda message: self._console(message.type, message.text))
        page.on("pageerror", lambda error: self._console("pageerror", error))
        page.on("requestfailed", self._request_failed)

    def step(self, step_id: str, goal: str, *, safe_to_retry: bool = True) -> None:
        self.current_step = {"id": step_id, "goal": goal, "safeToRetry": safe_to_retry, "startedAt": now()}
        self.steps.append(dict(self.current_step))

    async def evidence(self, page, phase: str, *, locator=None, locator_description="", authoritative_state=None, expected_state=None, result="observed"):
        self.directory.mkdir(parents=True, exist_ok=True)
        shots = self.directory / "screenshots"
        shots.mkdir(exist_ok=True)
        resolved_count = None
        if locator is not None:
            try:
                resolved_count = await locator.count()
            except Exception:
                pass
        state = await self._page_state(page)
        expected, actual = expected_state or {}, authoritative_state or {}
        entry = {"time": now(), "stepId": self.current_step.get("id"), "goal": self.current_step.get("goal"),
                 "phase": phase, "locator": clean(locator_description, 2000), "resolvedCount": resolved_count,
                 "expectedState": expected, "authoritativeState": actual, "pageState": state, "result": result}
        if result == "failed" and expected and all(actual.get(key) == value for key, value in expected.items()):
            entry["diagnosticHint"] = "authoritative-state-satisfied-but-script-failed: validation rule may be wrong or too strict"
        self.steps.append(entry)
        safe_phase = re.sub(r"[^a-zA-Z0-9_-]+", "-", phase).strip("-") or "evidence"
        safe_step = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(self.current_step.get("id", "step"))).strip("-") or "step"
        try:
            await page.screenshot(path=str(shots / f"{len(self.steps):03d}-{safe_step}-{safe_phase}.png"), full_page=False, timeout=15_000)
        except Exception:
            pass
        return entry

    def _console(self, kind, text) -> None:
        if kind in {"error", "warning", "pageerror"}:
            self.console.append({"time": now(), "type": kind, "text": clean(text, 4000)})
            self.console = self.console[-200:]

    def _request_failed(self, request) -> None:
        self.network_errors.append({
            "time": now(), "method": request.method, "url": clean_url(request.url), "failure": clean(request.failure, 1000)
        })
        self.network_errors = self.network_errors[-200:]

    async def write_failure(self, page, error: BaseException) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        shots = self.directory / "screenshots"
        shots.mkdir(exist_ok=True)
        state = await self._page_state(page)
        for name, full_page in (("failure-full-page.png", True), ("failure-viewport.png", False)):
            try:
                await page.screenshot(path=str(shots / name), full_page=full_page, timeout=15_000)
            except Exception:
                pass
        try:
            accessibility = clean(await page.locator("body").aria_snapshot(timeout=5000), 30_000)
        except Exception as exc:
            accessibility = f"Accessibility snapshot unavailable: {clean(exc, 1000)}"
        error_data = {
            "capturedAt": now(), "type": type(error).__name__, "message": clean(error, 8000),
            "step": self.current_step, "safeToRetry": self.current_step.get("safeToRetry", False),
            "traceback": clean("".join(traceback.format_exception(error)), 30_000),
        }
        run = {"schema": "portable-browser-diagnostic", "version": 2, "python": sys.version, "config": self.config, "page": state}
        self._json("error.json", error_data)
        self._json("run.json", run)
        self._json("page-state.json", state)
        self._json("console.json", self.console)
        self._json("network-errors.json", self.network_errors)
        (self.directory / "steps.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in self.steps), encoding="utf-8")
        (self.directory / "accessibility.txt").write_text(accessibility, encoding="utf-8")
        (self.directory / "README.md").write_text(
            f"# Google Ads 自动化诊断包\n\n当前步骤：`{self.current_step['id']}` — {self.current_step['goal']}\n\n"
            "请依次检查 error.json、run.json、page-state.json、steps.jsonl、accessibility、控制台、网络错误和截图。"
            "截图可能包含业务信息，分享前请人工检查。\n", encoding="utf-8"
        )
        return self.directory

    async def _page_state(self, page) -> dict:
        try:
            state = await page.evaluate("""
              () => { const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'};
                const text=e=>(e.innerText||e.textContent||'').replace(/\\s+/g,' ').trim();
                const dialogs=[...document.querySelectorAll('[role=dialog],[role=alertdialog]')].filter(visible), scope=dialogs.at(-1)||document.body;
                return {title:document.title,dialogDepth:dialogs.length,buttons:[...scope.querySelectorAll('button,[role=button]')].filter(visible).map(e=>e.getAttribute('aria-label')||text(e)).filter(Boolean).slice(0,60),visibleText:text(scope).slice(0,6000)}; }
            """)
            state.update({"url": clean_url(page.url), "title": clean(state.get("title"), 500), "visibleText": clean(state.get("visibleText"), 6000)})
            return state
        except Exception as exc:
            return {"url": clean_url(getattr(page, "url", "")), "captureError": clean(exc, 1000)}

    def _json(self, name: str, value) -> None:
        (self.directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
