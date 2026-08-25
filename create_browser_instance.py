from instance_manager import add_instance


def main() -> None:
    print("========== 创建浏览器自动化实例 ==========")
    while True:
        name = input("实例名称（例如：广告户 A）：").strip()
        if name:
            break
        print("实例名称不能为空。")
    add_instance(name, None)
    input("\n创建完成。按 Enter 关闭窗口。")


if __name__ == "__main__":
    main()
