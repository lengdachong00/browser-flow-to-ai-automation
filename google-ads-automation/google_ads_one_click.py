import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "google_ads_config.json"
EXAMPLE = ROOT / "google_ads_config.example.json"


def ask(label: str, default: str = "") -> str:
    suffix = f"（默认：{default}）" if default else ""
    while True:
        value = input(f"{label}{suffix}：").strip()
        if value:
            return value
        if default:
            return default
        print("此项不能为空，请重新输入。")


def ensure_config(config_path: Path) -> bool:
    if config_path.exists():
        return False
    config = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    print("\n========== Google Ads 首次配置 ==========")
    config["campaign_name"] = ask("广告系列名称")
    config["business_website"] = ask("商家网站（包含 https://）")
    config["bidding_focus"] = ask("出价目标", config["bidding_focus"])
    config["location"] = ask("投放地区", config["location"])
    config["language"] = ask("语言", config["language"])
    config["dry_run"] = True
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"配置已保存：{config_path}")
    print("首次运行保持 dry_run=true，只验证页面入口，不创建广告系列草稿。\n")
    return True


def install_if_needed() -> None:
    if importlib.util.find_spec("playwright"):
        return
    print("正在安装 Playwright，请保持网络连接……")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Ads 专用 Chrome 与自动化启动器")
    parser.add_argument("--browser-only", action="store_true", help="只打开可被脚本接管的专用 Chrome")
    parser.add_argument("--instance", help="通用浏览器实例管理器创建的实例 ID")
    parser.add_argument("--config", default=str(CONFIG), help="Google Ads 工作流配置文件")
    parser.add_argument("--control-file", help="任务中心写入 p/r/q 命令的控制文件")
    args = parser.parse_args()

    config_path = Path(args.config)
    ensure_config(config_path)
    install_if_needed()
    print("========== 启动 Google Ads 专用 Chrome ==========")
    browser_command = [sys.executable, str(ROOT / "start_browser.py"), "--config", str(config_path)]
    if args.instance:
        browser_command.extend(["--instance", args.instance])
    subprocess.check_call(browser_command)
    if args.browser_only:
        print("专用 Chrome 已打开。请手动登录或准备页面；之后可运行“Google Ads 自动化”接管。")
        return 0
    print("\n========== 启动 Google Ads 自动化 ==========")
    print("运行期间请不要操作同一个浏览器窗口。")
    print("控制命令：p 暂停，r 继续，q 安全停止；没有 n 命令。\n")
    flow_command = [sys.executable, str(ROOT / "google_ads_flow.py"), "--config", str(config_path)]
    if args.instance:
        repository_root = ROOT.parent
        if str(repository_root) not in sys.path:
            sys.path.insert(0, str(repository_root))
        from automation_runtime.instances import get_instance
        instance = get_instance(args.instance)
        flow_command.extend(["--cdp-url", instance.cdp_url, "--instance-id", instance.id])
    if args.control_file:
        flow_command.extend(["--control-file", args.control_file])
    return subprocess.call(flow_command)


if __name__ == "__main__":
    raise SystemExit(main())
