import base64
import json
import os
import socket
import subprocess
import time
import urllib.request
import uuid
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path


APP_NAME = "BrowserAutomation"
DEFAULT_PORT = 9223


def runtime_root() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / ".browser-automation"
    return base / APP_NAME


def registry_path() -> Path:
    return runtime_root() / "instances.json"


@dataclass(frozen=True)
class BrowserInstance:
    id: str
    name: str
    profile_dir: str
    cdp_url: str
    created_at: str


def _read_registry() -> list[BrowserInstance]:
    path = registry_path()
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [BrowserInstance(**item) for item in raw.get("instances", [])]


def list_instances() -> list[BrowserInstance]:
    return _read_registry()


def save_instances(instances: list[BrowserInstance]) -> None:
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "instances": [asdict(item) for item in instances]}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def get_instance(identifier: str) -> BrowserInstance:
    identifier = identifier.strip()
    instances = list_instances()
    for item in instances:
        if item.id == identifier:
            return item
    matches = [item for item in instances if item.name.casefold() == identifier.casefold()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise RuntimeError(f"存在多个同名实例，请输入完整实例 ID：{identifier}")
    raise RuntimeError(f"未找到浏览器实例：{identifier}。请输入第一行的 instance-xxxxxxxx，或唯一实例名称。")


def port_from_url(cdp_url: str) -> int:
    try:
        return int(cdp_url.rsplit(":", 1)[1].rstrip("/"))
    except (IndexError, ValueError) as exc:
        raise RuntimeError(f"无效的 cdp_url：{cdp_url}") from exc


def _port_is_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.2)
        return probe.connect_ex(("127.0.0.1", port)) != 0


def next_available_port(instances: list[BrowserInstance] | None = None) -> int:
    reserved = {port_from_url(item.cdp_url) for item in (instances or list_instances())}
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 500):
        if port not in reserved and _port_is_available(port):
            return port
    raise RuntimeError("未找到可用的本机浏览器调试端口")


def create_instance(name: str, *, port: int | None = None) -> BrowserInstance:
    name = name.strip()
    if not name:
        raise RuntimeError("实例名称不能为空")
    instances = list_instances()
    if any(item.name.casefold() == name.casefold() for item in instances):
        raise RuntimeError(f"已存在同名实例：{name}")
    selected_port = port if port is not None else next_available_port(instances)
    if selected_port in {port_from_url(item.cdp_url) for item in instances} or not _port_is_available(selected_port):
        raise RuntimeError(f"端口不可用：{selected_port}")
    instance_id = f"instance-{uuid.uuid4().hex[:8]}"
    profile = runtime_root() / "profiles" / instance_id
    profile.mkdir(parents=True, exist_ok=True)
    instance = BrowserInstance(
        id=instance_id,
        name=name,
        profile_dir=str(profile),
        cdp_url=f"http://127.0.0.1:{selected_port}",
        created_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    )
    save_instances([*instances, instance])
    return instance


def chrome_candidates(configured_path: str = "") -> list[Path]:
    paths = [
        configured_path,
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    return [Path(path) for path in paths if path]


def find_chrome(configured_path: str = "") -> Path:
    for candidate in chrome_candidates(configured_path):
        if candidate.is_file():
            return candidate.resolve()
    raise RuntimeError("未找到正式版 Google Chrome。请安装 Chrome 后重试。")


def endpoint_info(cdp_url: str) -> dict | None:
    try:
        with urllib.request.urlopen(f"{cdp_url.rstrip('/')}/json/version", timeout=1) as response:
            return json.loads(response.read().decode("utf-8")) if response.status == 200 else None
    except Exception:
        return None


def launch_arguments(instance: BrowserInstance, start_url: str = "https://www.google.com/") -> str:
    return " ".join([
        f'--remote-debugging-port={port_from_url(instance.cdp_url)}',
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        f'--user-data-dir="{instance.profile_dir}"',
        "--window-size=1600,900",
        start_url,
    ])


def ensure_running(instance: BrowserInstance, *, start_url: str = "https://www.google.com/", chrome_path: str = "") -> None:
    existing = endpoint_info(instance.cdp_url)
    if existing:
        product = existing.get("Browser", "未知浏览器")
        if "Chrome" not in product:
            raise RuntimeError(f"实例端口被非 Google Chrome 浏览器占用：{product}")
        print(f"实例已就绪：{instance.name}（{instance.cdp_url}）")
        return
    executable = find_chrome(chrome_path)
    Path(instance.profile_dir).mkdir(parents=True, exist_ok=True)
    command = [
        str(executable),
        f"--remote-debugging-port={port_from_url(instance.cdp_url)}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={instance.profile_dir}",
        "--window-size=1600,900",
        start_url,
    ]
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    for _ in range(40):
        if endpoint_info(instance.cdp_url):
            print(f"已打开普通 Chrome：{instance.name}")
            return
        time.sleep(0.25)
    raise RuntimeError("Chrome 已启动，但实例端口未就绪")


def create_desktop_shortcut(instance: BrowserInstance, *, chrome_path: str = "") -> None:
    """生成直接启动 chrome.exe 的普通桌面快捷方式，不经过 CMD 或 Python。"""
    executable = find_chrome(chrome_path)
    safe = lambda value: str(value).replace("'", "''")
    name = safe(f"Chrome - {instance.name}")
    target = safe(executable)
    args = safe(launch_arguments(instance))
    working_dir = safe(executable.parent)
    script = "\n".join([
        "$shell = New-Object -ComObject WScript.Shell",
        "$desktop = $shell.SpecialFolders.Item('Desktop')",
        f"$link = $shell.CreateShortcut((Join-Path $desktop '{name}.lnk'))",
        f"$link.TargetPath = '{target}'",
        f"$link.Arguments = '{args}'",
        f"$link.WorkingDirectory = '{working_dir}'",
        f"$link.IconLocation = '{target},0'",
        "$link.Save()",
    ])
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], check=True)


def desktop_directories() -> list[Path]:
    candidates = [Path.home() / "Desktop"]
    for variable in ("OneDriveCommercial", "OneDriveConsumer", "OneDrive"):
        value = os.environ.get(variable)
        if value:
            candidates.append(Path(value) / "Desktop")
    return list(dict.fromkeys(path for path in candidates if path.is_dir()))


def instance_shortcuts(instance: BrowserInstance) -> list[Path]:
    name = f"Chrome - {instance.name}.lnk"
    return [directory / name for directory in desktop_directories() if (directory / name).is_file()]


def _is_reparse_point(path: Path) -> bool:
    attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    return bool(attributes & 0x0400) or path.is_symlink()


def _validate_owned_profile(instance: BrowserInstance) -> Path:
    profile = Path(instance.profile_dir)
    expected_parent = (runtime_root() / "profiles").resolve()
    if profile.parent.resolve() != expected_parent:
        raise RuntimeError("拒绝删除：实例资料库不在受管理的 profiles 目录中")
    if not profile.exists() or not profile.is_dir():
        raise RuntimeError("拒绝删除：实例资料库不存在或不是目录")
    if _is_reparse_point(profile):
        raise RuntimeError("拒绝删除：实例资料库是符号链接或重解析点")
    for child in profile.rglob("*"):
        if _is_reparse_point(child):
            raise RuntimeError(f"拒绝删除：资料库内包含符号链接或重解析点：{child}")
    return profile


def deletion_preview(instance: BrowserInstance) -> dict:
    return {
        "instance": instance,
        "profile": _validate_owned_profile(instance),
        "shortcuts": instance_shortcuts(instance),
        "registry": registry_path(),
        "running": endpoint_info(instance.cdp_url) is not None,
    }


def delete_instance(instance: BrowserInstance) -> None:
    preview = deletion_preview(instance)
    if preview["running"]:
        raise RuntimeError("实例 Chrome 仍在运行。请先关闭该实例的 Chrome，再删除。")
    # 先删除已明确列出的快捷方式；任何失败都会停止，避免继续删资料库。
    for shortcut in preview["shortcuts"]:
        shortcut.unlink()
    shutil.rmtree(preview["profile"])
    save_instances([item for item in list_instances() if item.id != instance.id])
