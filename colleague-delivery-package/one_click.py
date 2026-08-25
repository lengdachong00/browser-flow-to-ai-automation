import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
TEMPLATE_PATH = ROOT / "config.json"
CONFIG_PATH = ROOT / "config.local.json"
CONFIGURED = ROOT / ".configured"
INSTALLED = ROOT / ".installed"


def ask(label: str, default: str = "", required: bool = True) -> str:
    suffix = f"（默认：{default}）" if default else ""
    while True:
        value = input(f"{label}{suffix}：").strip()
        if value:
            return value
        if default:
            return default
        if not required:
            return ""
        print("此项不能为空，请重新输入。")


def configure() -> None:
    source = CONFIG_PATH if CONFIG_PATH.exists() else TEMPLATE_PATH
    current = json.loads(source.read_text(encoding="utf-8")) if source.exists() else {}
    print("\n========== 首次配置 ==========")
    print("请按提示输入；输入错误时可稍后双击“重新配置.cmd”。\n")
    current["start_url"] = ask("广告管理工具起点网址", current.get("start_url", ""))
    current["dataset"] = ask("数据集名称", current.get("dataset", "test"))
    current["conversion_event"] = ask("转化事件", current.get("conversion_event", "购物"))
    current["location"] = ask("投放地区", current.get("location", "巴基斯坦"))
    current["destination_url"] = ask("广告落地页网址（包含 https://）", current.get("destination_url", ""))
    current["primary_text"] = ask("广告正文", current.get("primary_text", ""))
    current["headline"] = ask("广告标题", current.get("headline", ""))
    current["call_to_action"] = ask("行动号召", current.get("call_to_action", "玩游戏"))
    current["image_folder"] = ask("图片文件夹完整路径", current.get("image_folder", ""))
    current.update({
        "profile_dir": "browser-profile",
        "connection_mode": "cdp",
        "cdp_url": "http://127.0.0.1:9222",
        "timeout_ms": 30000,
        "slow_mo_ms": 700,
        "viewport_width": 1600,
        "viewport_height": 900,
        "manual_start": True,
        "keep_browser_open": True,
        "upload_timeout_ms": 180000,
        "popup_guard_enabled": True,
    })
    CONFIG_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    CONFIGURED.write_text("configured", encoding="utf-8")
    print("配置已保存。\n")


def install_if_needed() -> None:
    if INSTALLED.exists() and importlib.util.find_spec("playwright"):
        return
    print("========== 首次安装 ==========")
    print("正在安装运行组件，请保持网络连接，可能需要几分钟……")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
    subprocess.check_call([sys.executable, "-m", "playwright", "install", "chromium"])
    INSTALLED.write_text("installed", encoding="utf-8")
    print("运行组件安装完成。\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--configure", action="store_true")
    args = parser.parse_args()
    if args.configure or not CONFIGURED.exists():
        configure()
        if args.configure:
            input("重新配置完成，按 Enter 关闭窗口。")
            return 0
    install_if_needed()
    print("========== 启动常驻浏览器 ==========")
    subprocess.check_call([sys.executable, str(ROOT / "start_browser.py")])
    print("\n========== 启动广告任务 ==========")
    return subprocess.call([sys.executable, str(ROOT / "fb_ads_flow.py"), "--config", str(CONFIG_PATH)])


if __name__ == "__main__":
    raise SystemExit(main())
