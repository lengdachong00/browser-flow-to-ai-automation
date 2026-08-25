import json
import subprocess
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parent


def endpoint_ready(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/json/version", timeout=1) as response:
            return response.status == 200
    except Exception:
        return False


def main() -> None:
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    cdp_url = config.get("cdp_url", "http://127.0.0.1:9222")
    if endpoint_ready(cdp_url):
        print("常驻 Chromium 已经在运行，无需重复启动。")
        return

    with sync_playwright() as pw:
        executable = pw.chromium.executable_path

    profile = (ROOT / config.get("profile_dir", "browser-profile")).resolve()
    profile.mkdir(parents=True, exist_ok=True)
    port = cdp_url.rsplit(":", 1)[-1]
    command = [
        executable,
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile}",
        f"--window-size={config.get('viewport_width', 1600)},{config.get('viewport_height', 900)}",
        config["start_url"],
    ]
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags |= subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
    for _ in range(40):
        if endpoint_ready(cdp_url):
            print(f"常驻 Chromium 已启动：{cdp_url}")
            print("以后不要用任务脚本关闭浏览器；需要时直接运行 python fb_ads_flow.py。")
            return
        time.sleep(0.25)
    raise RuntimeError("Chromium 已启动，但远程控制端口未就绪")


if __name__ == "__main__":
    main()
