import argparse

from automation_runtime.instances import (
    create_desktop_shortcut,
    create_instance,
    ensure_running,
    deletion_preview,
    delete_instance,
    get_instance,
    list_instances,
)


def show_instances() -> None:
    items = list_instances()
    if not items:
        print("尚未创建浏览器实例。")
        return
    for item in items:
        print(f"{item.id}\n  名称：{item.name}\n  端口：{item.cdp_url}\n  资料库：{item.profile_dir}")


def add_instance(name: str, port: int | None) -> None:
    instance = create_instance(name, port=port)
    create_desktop_shortcut(instance)
    print(f"已创建：{instance.name}")
    print(f"桌面快捷方式：Chrome - {instance.name}")
    print("首次请双击该 Chrome 快捷方式，并手动登录需要的平台账号。实例尚未绑定任何自动化脚本。")


def add_instances(names: list[str]) -> None:
    cleaned = [name.strip() for name in names if name.strip()]
    if not cleaned:
        raise RuntimeError("至少提供一个实例名称")
    for name in cleaned:
        add_instance(name, None)


def remove_instance(instance_id: str) -> None:
    instance = get_instance(instance_id)
    preview = deletion_preview(instance)
    print(f"实例：{instance.name}（{instance.id}）")
    print(f"资料库：{preview['profile']}")
    print(f"注册记录：{preview['registry']}")
    print("桌面快捷方式：")
    for shortcut in preview["shortcuts"]:
        print(f"- {shortcut}")
    if preview["running"]:
        raise RuntimeError("实例 Chrome 正在运行；请先关闭该实例的浏览器。")
    expected = f"DELETE {instance.id}"
    answer = input(f"输入 {expected} 确认永久删除，其他输入取消：").strip()
    if answer != expected:
        print("已取消；未删除任何文件。")
        return
    delete_instance(instance)
    print("实例资料库、注册记录和已列出的桌面快捷方式已删除。")


def interactive() -> None:
    while True:
        print("\n浏览器实例管理器\n1. 查看实例\n2. 新增实例\n3. 批量新增实例\n4. 打开实例\n5. 删除实例\n6. 退出")
        choice = input("请选择：").strip()
        if choice == "1":
            show_instances()
        elif choice == "2":
            add_instance(input("实例名称（如：广告户 A）："), None)
        elif choice == "3":
            add_instances(input("实例名称（用英文逗号分隔，如：广告户 A,广告户 B）：").split(","))
        elif choice == "4":
            ensure_running(get_instance(input("实例 ID：").strip()))
        elif choice == "5":
            remove_instance(input("要删除的实例 ID：").strip())
        elif choice == "6":
            return
        else:
            print("无效选择。")


def main() -> None:
    parser = argparse.ArgumentParser(description="浏览器自动化实例管理器")
    sub = parser.add_subparsers(dest="command")
    add = sub.add_parser("add")
    add.add_argument("--name", required=True)
    add.add_argument("--port", type=int)
    batch = sub.add_parser("add-batch")
    batch.add_argument("--names", required=True, help="用英文逗号分隔的实例名称")
    open_cmd = sub.add_parser("open")
    open_cmd.add_argument("instance_id")
    delete_cmd = sub.add_parser("delete")
    delete_cmd.add_argument("instance_id")
    sub.add_parser("list")
    args = parser.parse_args()
    if args.command == "add":
        add_instance(args.name, args.port)
    elif args.command == "add-batch":
        add_instances(args.names.split(","))
    elif args.command == "open":
        ensure_running(get_instance(args.instance_id))
    elif args.command == "delete":
        remove_instance(args.instance_id)
    elif args.command == "list":
        show_instances()
    else:
        interactive()


if __name__ == "__main__":
    main()
