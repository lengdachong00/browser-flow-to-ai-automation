import json
import os
import shutil
import unittest
from pathlib import Path

from diagnostics import DiagnosticRecorder, sanitize_config, sanitize_text, sanitize_url


class FakeLocator:
    async def aria_snapshot(self, timeout=0):
        return '- heading "广告设置"\n- button "下一页"'


class FakePage:
    url = "https://adsmanager.facebook.com/create?act=123456789012345&campaign_id=999999999"

    def on(self, _event, _callback):
        return None

    def locator(self, _selector):
        return FakeLocator()

    async def evaluate(self, _script):
        return {
            "title": "广告账户 123456789012345",
            "dialogDepth": 1,
            "headings": ["设置创意"],
            "buttons": [{"name": "下一页", "enabled": False}],
            "fields": [{"role": "textbox", "name": "广告名称", "enabled": True}],
            "visibleText": "账户 123456789012345 正在等待素材处理",
        }

    async def screenshot(self, path, full_page, timeout):
        Path(path).write_bytes(b"fake-png")


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def test_sanitizers(self):
        self.assertEqual(sanitize_url("https://example.com/a?token=secret#x"), "https://example.com/a")
        self.assertNotIn("123456789", sanitize_text("account 123456789"))
        cleaned = sanitize_config({"cdp_url": "http://localhost:9222", "image_folder": "C:/private/assets", "timeout_ms": 10})
        self.assertEqual(cleaned["cdp_url"], "[REDACTED]")
        self.assertEqual(cleaned["image_folder"], "assets")

    async def test_writes_portable_bundle(self):
        test_root = Path(os.environ.get("DIAGNOSTIC_TEST_ROOT", Path(__file__).parent / "test-data"))
        test_root.mkdir(exist_ok=True)
        directory = None
        try:
            recorder = DiagnosticRecorder(test_root, {"destination_url": "https://example.com/path?secret=yes"})
            recorder.step("upload", "等待上传完成")
            directory = await recorder.write_failure(FakePage(), RuntimeError("未找到按钮 123456789012345"))

            expected = {
                "README.md", "error.json", "run.json", "page-state.json", "steps.jsonl",
                "accessibility.txt", "console.json", "network-errors.json", "screenshots",
            }
            self.assertTrue(expected.issubset({item.name for item in directory.iterdir()}))
            error = json.loads((directory / "error.json").read_text(encoding="utf-8"))
            state = json.loads((directory / "page-state.json").read_text(encoding="utf-8"))
            self.assertEqual(error["step"]["id"], "upload")
            self.assertNotIn("123456789012345", error["message"])
            self.assertNotIn("?", state["url"])
            self.assertNotIn("123456789012345", state["visibleText"])
        finally:
            if directory and directory.parent.resolve() == test_root.resolve():
                shutil.rmtree(directory, ignore_errors=True)

    async def test_evidence_records_locator_state_and_validation_mismatch(self):
        test_root = Path(os.environ.get("DIAGNOSTIC_TEST_ROOT", Path(__file__).parent / "test-data"))
        test_root.mkdir(exist_ok=True)
        directory = None
        try:
            recorder = DiagnosticRecorder(test_root, {})
            recorder.step("language:commit", "提交语言")
            entry = await recorder.evidence(
                FakePage(), "after-commit", locator_description="main > language card",
                authoritative_state={"selected": True}, expected_state={"selected": True}, result="failed",
            )
            directory = recorder.directory
            self.assertIn("validation rule may be wrong", entry["diagnosticHint"])
            self.assertTrue(any(item.name.endswith("after-commit.png") for item in (directory / "screenshots").iterdir()))
        finally:
            if directory and directory.parent.resolve() == test_root.resolve():
                shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
