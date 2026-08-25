import argparse
import json
import os
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent
REPOSITORY_ROOT = ROOT.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from automation_runtime.instances import (  # noqa: E402
    BrowserInstance,
    endpoint_info,
    ensure_running,
    find_chrome as find_chrome_executable,
    get_instance,
    port_from_url,
)


def profile_directory(config: dict) -> Path:
    configured = str(config.get("profile_dir", "")).strip()
    if configured:
        return Path(configured).expanduser().resolve()
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else ROOT / "runtime"
    return (base / "GoogleAdsAutomation" / "browser-profile").resolve()


def legacy_instance(config: dict) -> BrowserInstance:
    return BrowserInstance(
        id="legacy-google-ads",
        name="Google Ads 默认实例",
        profile_dir=str(profile_directory(config)),
        cdp_url=config.get("cdp_url", "http://127.0.0.1:9223"),
        created_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="启动可被 Playwright 接管的正式 Google Chrome")
    parser.add_argument("--instance", help="通用浏览器实例 ID")
    parser.add_argument("--config", default=str(ROOT / "google_ads_config.json"))
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    instance = get_instance(args.instance) if args.instance else legacy_instance(config)
    ensure_running(
        instance,
        start_url=config["start_url"],
        chrome_path=config.get("chrome_executable", ""),
    )


if __name__ == "__main__":
    main()
