from instance_manager import remove_instance, show_instances


def main() -> None:
    print("========== 删除浏览器自动化实例 ==========")
    show_instances()
    identifier = input("请输入要删除的实例 ID 或唯一名称：").strip()
    try:
        remove_instance(identifier)
    except RuntimeError as exc:
        print(f"\n[未删除] {exc}")
    input("\n操作完成。按 Enter 关闭窗口。")


if __name__ == "__main__":
    main()
