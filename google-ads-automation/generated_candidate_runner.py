"""Fixed-runtime adapter for the current deterministic two-recording candidate."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from playwright.async_api import async_playwright


ROOT = Path(__file__).resolve().parent
REPOSITORY_ROOT = ROOT.parent
CANDIDATE_ROOT = REPOSITORY_ROOT / "google_ads_v0415_candidate"

for path in (ROOT, REPOSITORY_ROOT, CANDIDATE_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from automation_runtime.instances import get_instance, runtime_root
from diagnostics import DiagnosticRecorder


class RuntimeControl:
    def __init__(self, control_file: Path | None) -> None:
        self.control_file = control_file
        self.offset = 0
        self.paused = False
        self.stopped = False
        self.stop_reason = ""

    def _commands(self) -> list[str]:
        if self.control_file is None:
            return []
        self.control_file.parent.mkdir(parents=True, exist_ok=True)
        self.control_file.touch(exist_ok=True)
        with self.control_file.open("r", encoding="utf-8") as handle:
            handle.seek(self.offset)
            lines = handle.readlines()
            self.offset = handle.tell()
        return [line.strip().lower() for line in lines]

    def _poll(self) -> None:
        for command in self._commands():
            if command == "p":
                self.paused = True
                print("[暂停] 当前动作结束后暂停。", flush=True)
            elif command == "r":
                self.paused = False
                print("[继续] 脚本已恢复执行。", flush=True)
            elif command == "q":
                self.stopped = True
                self.paused = False
                print("[停止] 已收到安全停止请求。", flush=True)

    async def checkpoint(self, step_id: str, message: str, *, risk: str = "low") -> None:
        # The candidate's business boundary (create a new draft, never publish)
        # was confirmed before compilation. Generic recorded clicks are labelled
        # ``side-effect`` conservatively, but must not turn into one prompt per
        # step. Only genuinely high/manual-review checkpoints auto-pause; p/r/q
        # remain available at every checkpoint through the control file.
        if risk in {"high", "high-risk", "manual_review", "manual-review"}:
            self.paused = True
            print(f"[暂停] {step_id} | 风险={risk} | {message}", flush=True)
            print("[等待] 请在任务中心输入 r <实例名> 继续，或 q <实例名> 安全停止。", flush=True)
        else:
            print(f"[检查点] {step_id} | 风险={risk} | {message}", flush=True)
        while True:
            self._poll()
            if self.stopped:
                raise RuntimeError("用户请求安全停止")
            if not self.paused:
                return
            await asyncio.sleep(0.15)

    async def safe_stop(self, reason: str) -> None:
        self.stopped = True
        self.stop_reason = reason
        print(f"[停止] {reason}", flush=True)


def load_workflow():
    path = CANDIDATE_ROOT / "workflow.py"
    spec = importlib.util.spec_from_file_location("generated_google_ads_current_candidate", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载候选工作流：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run_workflow


def usable_page(context):
    pages = [page for page in context.pages if not page.url.startswith(("chrome://", "about:", "edge://"))]
    ads_pages = [page for page in pages if "ads.google.com" in page.url]
    return (ads_pages or pages or [None])[-1]


async def run(args) -> int:
    config_path = Path(args.config).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    instance = get_instance(args.instance)
    run_dir = runtime_root() / "runs" / "google_ads_generated_candidate" / instance.id
    diagnostics = DiagnosticRecorder(run_dir / "diagnostics", config)
    control = RuntimeControl(Path(args.control_file).resolve() if args.control_file else None)
    run_workflow = load_workflow()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.connect_over_cdp(instance.cdp_url)
        if not browser.contexts:
            raise RuntimeError("浏览器实例没有可用上下文")
        context = browser.contexts[0]
        page = usable_page(context)
        if page is None:
            page = await context.new_page()
        if "ads.google.com" not in page.url:
            print("[导航] 正在打开 Google Ads 广告系列入口。", flush=True)
            await page.goto("https://ads.google.com/aw/campaigns", wait_until="domcontentloaded", timeout=90_000)
        diagnostics.attach(page)
        print(f"[阶段] 已连接独立生成候选工作流：{instance.name} | {page.url}", flush=True)
        try:
            await run_workflow(page, config, control, diagnostics)
            if control.stopped:
                print("[停止] 工作流已安全停止。", flush=True)
                bundle = await diagnostics.write_failure(page, RuntimeError(control.stop_reason or "业务工作流安全停止"))
                print(f"诊断包：{bundle}", flush=True)
                return 1
            print("[完成] 候选工作流已到达结束边界。", flush=True)
            return 0
        except Exception as exc:
            bundle = await diagnostics.write_failure(page, exc)
            print(f"[失败] {type(exc).__name__}: {exc}", flush=True)
            print(f"诊断包：{bundle}", flush=True)
            return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Ads 独立生成候选工作流固定运行时")
    parser.add_argument("--instance", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--control-file")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
