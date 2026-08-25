import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from automation_runtime.instances import endpoint_info, get_instance, list_instances, runtime_root


ROOT = Path(__file__).resolve().parent
CATALOG = ROOT / "workflow_catalog.json"
LOCAL_CATALOG = ROOT / "workflow_catalog.local.json"


@dataclass
class Task:
    workflow: dict
    instance: object
    process: subprocess.Popen
    log_path: Path
    log_file: object
    control_path: Path

    @property
    def status(self) -> str:
        code = self.process.poll()
        return "运行中" if code is None else ("已完成" if code == 0 else f"失败（退出码 {code}）")


def load_workflows() -> list[dict]:
    catalog = LOCAL_CATALOG if LOCAL_CATALOG.is_file() else CATALOG
    return json.loads(catalog.read_text(encoding="utf-8"))["workflows"]


def select_workflow(workflows: list[dict]) -> dict:
    for index, workflow in enumerate(workflows, start=1):
        print(f"{index}. {workflow['name']} ({workflow['id']})")
    choice = input("选择要运行的脚本：").strip()
    try:
        return workflows[int(choice) - 1]
    except (ValueError, IndexError) as exc:
        raise RuntimeError("无效的工作流选择") from exc


def select_instances() -> list:
    items = list_instances()
    if not items:
        raise RuntimeError("尚未创建浏览器实例")
    print("可用实例：")
    for item in items:
        status = "已就绪" if endpoint_info(item.cdp_url) else "未启动"
        print(f"- {item.id} | {item.name} | {item.cdp_url} | {status}")
    entered = input("输入一个或多个实例 ID/名称（用英文逗号分隔）：").split(",")
    selected = [get_instance(value.strip()) for value in entered if value.strip()]
    if not selected:
        raise RuntimeError("至少选择一个实例")
    if len({item.id for item in selected}) != len(selected):
        raise RuntimeError("同一实例只能选择一次")
    not_ready = [item.name for item in selected if not endpoint_info(item.cdp_url)]
    if not_ready:
        raise RuntimeError(f"以下实例的 Chrome 尚未以可接管方式打开：{', '.join(not_ready)}")
    return selected


def config_paths(workflow: dict, instances: list) -> dict[str, Path]:
    default = ROOT / workflow["default_config"]
    same = input("所有实例使用同一配置文件吗？[Y/n]：").strip().lower() not in {"n", "no"}
    if same:
        entered = input(f"配置文件（直接 Enter 使用 {default}）：").strip()
        path = Path(entered).expanduser() if entered else default
        return {item.id: path for item in instances}
    result = {}
    for item in instances:
        entered = input(f"{item.name} 的配置文件（直接 Enter 使用 {default}）：").strip()
        result[item.id] = Path(entered).expanduser() if entered else default
    return result


def launch(workflow: dict, instances: list, configs: dict[str, Path]) -> list[Task]:
    script = ROOT / workflow["script"]
    if not script.is_file():
        raise RuntimeError(f"工作流脚本不存在：{script}")
    for item in instances:
        if not configs[item.id].is_file():
            raise RuntimeError(f"配置文件不存在：{configs[item.id]}")

    run_id = time.strftime("%Y%m%d-%H%M%S")
    run_dir = runtime_root() / "controller-logs" / run_id
    control_dir = runtime_root() / "controller-controls" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    control_dir.mkdir(parents=True, exist_ok=True)
    hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    worker_env = os.environ.copy()
    worker_env["PYTHONIOENCODING"] = "utf-8"
    worker_env["PYTHONUTF8"] = "1"
    tasks: list[Task] = []
    for item in instances:
        log_path = run_dir / f"{workflow['id']}-{item.id}.log"
        control_path = control_dir / f"{workflow['id']}-{item.id}.commands"
        control_path.write_text("", encoding="utf-8")
        log_file = log_path.open("w", encoding="utf-8", buffering=1)
        command = [
            sys.executable, "-u", str(script), "--instance", item.id,
            "--config", str(configs[item.id]), "--control-file", str(control_path),
        ]
        process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            creationflags=hidden,
            env=worker_env,
        )
        tasks.append(Task(workflow, item, process, log_path, log_file, control_path))
        print(f"已在后台启动：{workflow['name']} - {item.name}")
    return tasks


def show_status(tasks: list[Task]) -> None:
    print("\n任务状态：")
    for task in tasks:
        log = recent_log(task)
        progress = "尚未输出阶段"
        for line in reversed(log.splitlines()):
            if any(marker in line for marker in ("[阶段]", "[执行]", "[等待]", "[校验]", "[失败]", "[暂停]", "[停止]")):
                progress = line.strip()
                break
        diagnostic = "—"
        for line in reversed(log.splitlines()):
            if "诊断包" in line and "：" in line:
                diagnostic = line.split("：", 1)[1].strip()
                break
        print(f"- {task.instance.name:<16} {task.status:<16}")
        print(f"  当前进度：{progress}")
        print(f"  最近诊断包：{diagnostic}")
        print(f"  日志：{task.log_path}")


def find_task(tasks: list[Task], identifier: str) -> Task:
    matches = [task for task in tasks if identifier in {task.instance.id, task.instance.name}]
    if len(matches) != 1:
        raise RuntimeError("未找到唯一任务；请使用实例名称或实例 ID")
    return matches[0]


def recent_log(task: Task) -> str:
    try:
        data = task.log_path.read_bytes()
        utf8 = data.decode("utf-8", errors="replace")
        # 兼容修复前由中文 Windows 代码页写入的历史日志。
        if "�" in utf8:
            gbk = data.decode("gbk", errors="replace")
            return gbk if gbk.count("�") < utf8.count("�") else utf8
        return utf8
    except OSError:
        return ""


def wait_for_feedback(task: Task, expected: str, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if expected in recent_log(task):
            return True
        if task.process.poll() is not None:
            return False
        time.sleep(0.1)
    return expected in recent_log(task)


def send(task: Task, command: str) -> None:
    if task.process.poll() is not None:
        raise RuntimeError(f"任务已结束：{task.instance.name}")
    with task.control_path.open("a", encoding="utf-8") as handle:
        handle.write(command + "\n")
    messages = {
        "p": ("[暂停]", "已确认暂停：当前动作结束后将暂停。"),
        "r": ("[继续]", "已确认继续：脚本已恢复执行。"),
        "q": ("[停止]", "已确认安全停止：正在结束当前任务。"),
    }
    marker, success = messages[command]
    if wait_for_feedback(task, marker):
        print(f"{success}（{task.instance.name}）")
    else:
        print(f"已发送 {command}：{task.instance.name}；暂未收到脚本确认，请使用 logs {task.instance.name} 查看。")


def tail_log(task: Task, lines: int = 25) -> None:
    try:
        content = recent_log(task).splitlines()
        print(f"\n--- {task.instance.name} 最近日志 ---")
        print("\n".join(content[-lines:]) or "（暂时没有输出）")
    except OSError as exc:
        print(f"无法读取日志：{exc}")


def control_loop(tasks: list[Task]) -> None:
    print("\n任务已在后台运行。命令：status、p <实例>、r <实例>、q（停止全部）、q <实例>、logs <实例>、help")
    while True:
        if all(task.process.poll() is not None for task in tasks):
            show_status(tasks)
            print("所有任务已结束。")
            break
        raw = input("任务中心> ").strip()
        if not raw:
            continue
        parts = raw.split(maxsplit=1)
        command = parts[0].lower()
        argument = parts[1].strip() if len(parts) > 1 else ""
        try:
            if command == "status":
                show_status(tasks)
            elif command == "q" and not argument:
                for task in tasks:
                    if task.process.poll() is None:
                        send(task, "q")
            elif command in {"p", "r", "q"} and argument == "all":
                for task in tasks:
                    if task.process.poll() is None:
                        send(task, command)
            elif command in {"p", "r", "q"} and argument:
                send(find_task(tasks, argument), command)
            elif command == "logs" and argument:
                tail_log(find_task(tasks, argument))
            elif command == "help":
                print("status | p <实例> | r <实例> | q（停止全部） | q <实例> | logs <实例>")
            else:
                print("无效命令。输入 help 查看用法。")
        except RuntimeError as exc:
            print(f"[提示] {exc}")
    for task in tasks:
        task.log_file.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="单窗口并行自动化任务中心")
    parser.add_argument("--list", action="store_true", help="列出已注册工作流")
    args = parser.parse_args()
    workflows = load_workflows()
    if args.list:
        for workflow in workflows:
            print(f"{workflow['id']}: {workflow['name']}")
        return
    workflow = select_workflow(workflows)
    instances = select_instances()
    configs = config_paths(workflow, instances)
    tasks = launch(workflow, instances, configs)
    control_loop(tasks)


if __name__ == "__main__":
    main()
