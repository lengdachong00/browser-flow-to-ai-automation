import os
from pathlib import Path


EXACT_NAMES = {"Google Ads 专用浏览器.lnk", "Google Ads 自动化.lnk"}
PREFIX = "运行 Google Ads 自动化 - "


def desktop_directories() -> list[Path]:
    candidates = [Path.home() / "Desktop"]
    for variable in ("OneDriveCommercial", "OneDriveConsumer", "OneDrive"):
        value = os.environ.get(variable)
        if value:
            candidates.append(Path(value) / "Desktop")
    unique: list[Path] = []
    for directory in candidates:
        if directory.is_dir() and directory not in unique:
            unique.append(directory)
    return unique


def is_legacy_shortcut(path: Path) -> bool:
    return path.is_file() and (
        path.name in EXACT_NAMES
        or (path.name.startswith(PREFIX) and path.suffix.casefold() == ".lnk")
    )


def find_targets() -> list[Path]:
    return [
        path
        for directory in desktop_directories()
        for path in directory.iterdir()
        if is_legacy_shortcut(path)
    ]


def main() -> None:
    targets = find_targets()
    if not targets:
        print("未找到旧 Google Ads 自动化快捷方式；未删除任何文件。")
        return
    print("将删除以下旧快捷方式：")
    for target in targets:
        print(f"- {target}")
    answer = input("输入 DELETE 确认删除，其他任何输入都会取消：").strip()
    if answer != "DELETE":
        print("已取消；未删除任何文件。")
        return
    for target in targets:
        try:
            target.unlink()
            print(f"已删除：{target.name}")
        except OSError as exc:
            print(f"删除失败，已停止：{target}\n{exc}")
            return


if __name__ == "__main__":
    main()
