import argparse
import asyncio
import json
import msvcrt
import re
import sys
from pathlib import Path

from playwright.async_api import Locator, Page, TimeoutError as PlaywrightTimeoutError, async_playwright

from diagnostics import DiagnosticRecorder


ROOT = Path(__file__).resolve().parent
SCREENSHOTS = ROOT / "screenshots"
CONTROL = None
POPUP_GUARD = None
DIAGNOSTICS = None

REPOSITORY_ROOT = ROOT.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))


class PopupGuard:
    SAFE_DIALOG_HINTS = (
        "功能导览", "新功能", "使用提示", "小贴士", "试用", "体验", "新手引导",
        "通知提示", "推荐功能", "改进建议", "稍后了解",
    )
    SAFE_BUTTONS = (
        "以后再说", "暂不", "知道了", "跳过", "不，谢谢", "稍后", "稍后提醒我",
        "关闭提示", "关闭导览",
    )
    DANGEROUS_HINTS = (
        "发布", "付款", "支付", "预算", "账单", "政策", "违规", "验证", "验证码",
        "权限", "删除", "移除", "停用", "账户受限", "身份确认", "复制广告", "设置创意",
    )

    def __init__(self, page: Page) -> None:
        self.page = page
        self.handled = set()

    async def dismiss_known(self) -> bool:
        dialogs = self.page.locator('[role="dialog"],[role="alertdialog"]')
        for index in range(await dialogs.count()):
            dialog = dialogs.nth(index)
            try:
                if not await dialog.is_visible():
                    continue
                text = re.sub(r"\s+", " ", (await dialog.inner_text())[:1500]).strip()
                if not text or any(hint in text for hint in self.DANGEROUS_HINTS):
                    continue
                if not any(hint in text for hint in self.SAFE_DIALOG_HINTS):
                    continue
                for label in self.SAFE_BUTTONS:
                    button = dialog.get_by_role("button", name=label, exact=True)
                    if await button.count() and await button.first.is_visible() and await button.first.is_enabled():
                        fingerprint = f"{label}:{text[:120]}"
                        if fingerprint in self.handled:
                            continue
                        await button.first.click()
                        self.handled.add(fingerprint)
                        print(f"[弹窗守卫] 已安全处理：{label}")
                        await self.page.wait_for_timeout(300)
                        return True
            except Exception:
                continue
        return False


class RunControl:
    def __init__(self, control_file: Path | None = None) -> None:
        self.running = asyncio.Event()
        self.running.set()
        self.stopped = False
        self.control_file = control_file
        self.control_offset = 0

    async def checkpoint(self) -> None:
        await self.running.wait()
        if self.stopped:
            raise RuntimeError("用户停止脚本")

    def _apply(self, command: str) -> None:
        command = command.strip().lower()
        if command == "p":
            self.running.clear()
            print("[暂停] 当前动作结束后暂停；输入 r 并按 Enter 继续。")
        elif command == "r":
            self.running.set()
            print("[继续] 脚本继续执行。")
        elif command == "q":
            self.stopped = True
            self.running.set()
            print("[停止] 正在安全停止脚本。")

    def _file_commands(self) -> list[str]:
        if not self.control_file:
            return []
        self.control_file.parent.mkdir(parents=True, exist_ok=True)
        self.control_file.touch(exist_ok=True)
        with self.control_file.open("r", encoding="utf-8") as handle:
            handle.seek(self.control_offset)
            commands = handle.readlines()
            self.control_offset = handle.tell()
        return commands

    async def command_loop(self) -> None:
        print("控制命令：p + Enter 暂停，r + Enter 继续，q + Enter 停止。")
        buffer = ""
        while not self.stopped:
            if self.control_file:
                for command in self._file_commands():
                    self._apply(command)
            elif msvcrt.kbhit():
                char = msvcrt.getwche()
                if char in "\r\n":
                    self._apply(buffer)
                    buffer = ""
                elif char == "\b":
                    buffer = buffer[:-1]
                else:
                    buffer += char
            await asyncio.sleep(0.1)


async def checkpoint() -> None:
    if CONTROL:
        await CONTROL.checkpoint()
    if POPUP_GUARD:
        await POPUP_GUARD.dismiss_known()


def diagnostic_step(step_id: str, goal: str, *, safe_to_retry: bool = True) -> None:
    if DIAGNOSTICS:
        DIAGNOSTICS.step(step_id, goal, safe_to_retry=safe_to_retry)


async def first_visible(*locators: Locator, timeout: int = 15_000) -> Locator:
    deadline = asyncio.get_running_loop().time() + timeout / 1000
    while asyncio.get_running_loop().time() < deadline:
        await checkpoint()
        for locator in locators:
            try:
                if await locator.first.is_visible(timeout=250):
                    return locator.first
            except Exception:
                pass
        await asyncio.sleep(0.2)
    raise PlaywrightTimeoutError("未找到可见的目标元素")


async def click(page: Page, label: str, *locators: Locator, timeout: int = 30_000) -> None:
    diagnostic_step(f"click:{label}", f"点击“{label}”")
    await checkpoint()
    print(f"[执行] {label}")
    target = await first_visible(*locators, timeout=timeout)
    await target.scroll_into_view_if_needed(timeout=timeout)
    await target.click(timeout=timeout)


async def choose_if_needed(page: Page, opener: Locator, desired: str, option: Locator) -> None:
    await checkpoint()
    try:
        current = " ".join(filter(None, [await opener.get_attribute("aria-label"), await opener.inner_text()]))
    except Exception:
        current = ""
    if desired in current:
        print(f"[跳过] 当前已经是：{desired}")
        return
    await opener.click(timeout=30_000)
    await option.wait_for(state="visible", timeout=30_000)
    await option.click(timeout=30_000)


async def choose_conversion_event(page: Page, desired: str) -> None:
    await checkpoint()
    opener = page.get_by_role("combobox", name=re.compile("事件|转化事件")).first
    try:
        current = " ".join(filter(None, [await opener.get_attribute("aria-label"), await opener.inner_text()]))
    except Exception:
        current = ""
    if desired in current:
        print(f"[跳过] 转化事件已经是：{desired}")
        return
    print(f"[执行] 选择转化事件：{desired}")
    await opener.click(timeout=30_000)
    await page.wait_for_timeout(300)
    focused = page.locator(":focus")
    try:
        if await focused.evaluate("el => ['INPUT','TEXTAREA'].includes(el.tagName) || el.isContentEditable"):
            await focused.fill(desired)
        else:
            await page.keyboard.type(desired)
    except Exception:
        await page.keyboard.type(desired)
    option = await first_visible(
        page.get_by_role("option", name=desired, exact=True),
        page.get_by_text(desired, exact=True),
        timeout=30_000,
    )
    await option.click(timeout=30_000)


async def ensure_dataset(page: Page, desired: str, retries: int = 2) -> None:
    for attempt in range(retries + 1):
        await checkpoint()
        opener = page.get_by_role("combobox", name=re.compile(r"Pixel|像素代码|数据集", re.I)).first
        try:
            await opener.wait_for(state="visible", timeout=12_000)
            await choose_if_needed(
                page,
                opener,
                desired,
                page.get_by_role("option", name=re.compile(rf"^{re.escape(desired)}(?:\s|$)", re.I)).first,
            )
            return
        except PlaywrightTimeoutError:
            if attempt >= retries:
                raise RuntimeError("数据集区域仍未出现；已刷新重试两次")
            print(f"[恢复] 数据集区域未出现，刷新页面（{attempt + 1}/{retries}）")
            await page.reload(wait_until="domcontentloaded", timeout=90_000)
            await page.wait_for_timeout(4_000)


async def remove_default_location(page: Page) -> None:
    await checkpoint()
    # 由已验证的影刀 XPath 转换而来：不依赖默认国家名称。
    xpath = '(//*[@role="region"][.//*[@role="combobox" and @placeholder="搜索地区"]]//*[@role="button"][.//*[normalize-space(.)="移除"] and not(.//*[@role="button"])])[last()]'
    remove = page.locator(f"xpath={xpath}")
    if await remove.count() == 0:
        raise RuntimeError("未找到默认地区的‘移除’按钮")
    print("[执行] 移除系统默认地区")
    await remove.scroll_into_view_if_needed(timeout=20_000)
    await remove.click(timeout=20_000)


async def find_region_summary(page: Page, attempts: int = 20) -> Locator:
    region = page.get_by_role("button", name=re.compile("地区.*包含")).first
    for attempt in range(attempts):
        await checkpoint()
        try:
            if await region.is_visible(timeout=400):
                print(f"[就绪] 已找到地区设置（滚动 {attempt} 次）")
                return region
        except Exception:
            pass
        moved = await page.evaluate("""
          () => {
            const candidates = [...document.querySelectorAll('div,main,section')]
              .filter(el => {
                const s = getComputedStyle(el), r = el.getBoundingClientRect();
                return el.scrollHeight > el.clientHeight + 100 &&
                  ['auto','scroll','overlay'].includes(s.overflowY) &&
                  r.width >= 400 && r.height >= 300 &&
                  r.left < innerWidth * 0.68 && r.right > innerWidth * 0.2;
              })
              .map(el => ({el, score: (el.scrollHeight-el.clientHeight) + el.clientHeight*0.5}))
              .sort((a,b) => b.score-a.score);
            const target = candidates[0]?.el;
            if (!target) return false;
            const before = target.scrollTop;
            target.scrollBy({top: Math.max(450, target.clientHeight * 0.7), behavior: 'auto'});
            return target.scrollTop !== before;
          }
        """)
        print(f"[滚动] 正在寻找地区设置 {attempt + 1}/{attempts}")
        await page.wait_for_timeout(500)
        if not moved and attempt >= 3:
            break
    raise RuntimeError("已滚动编辑区域，但仍未找到地区设置")


def numbered_images(folder: str) -> list[Path]:
    image_dir = Path(folder).expanduser()
    if not image_dir.is_dir():
        raise RuntimeError(f"图片文件夹不存在：{image_dir}")
    supported = {".jpg", ".jpeg", ".png", ".webp"}
    images = []
    seen_numbers = set()
    for path in image_dir.iterdir():
        if not path.is_file() or path.suffix.lower() not in supported:
            continue
        match = re.fullmatch(r"(\d+)", path.stem.strip())
        if not match:
            print(f"[跳过] 图片名不是纯数字：{path.name}")
            continue
        number = int(match.group(1))
        if number in seen_numbers:
            raise RuntimeError(f"存在重复图片编号 {number}，请只保留一种格式")
        seen_numbers.add(number)
        images.append((number, path))
    images.sort(key=lambda item: item[0])
    if not images:
        raise RuntimeError(f"图片文件夹中没有数字命名的图片：{image_dir}")
    return [path for _, path in images]


async def scroll_until_visible(page: Page, locator: Locator, label: str, attempts: int = 20) -> Locator:
    for attempt in range(attempts):
        await checkpoint()
        try:
            if await locator.first.is_visible(timeout=350):
                return locator.first
        except Exception:
            pass
        await page.evaluate("""
          () => {
            const candidates = [...document.querySelectorAll('div,main,section')]
              .filter(el => {
                const s = getComputedStyle(el), r = el.getBoundingClientRect();
                return el.scrollHeight > el.clientHeight + 100 &&
                  ['auto','scroll','overlay'].includes(s.overflowY) &&
                  r.width >= 400 && r.height >= 300 &&
                  r.left < innerWidth * 0.7 && r.right > innerWidth * 0.2;
              })
              .map(el => ({el, score: (el.scrollHeight-el.clientHeight) + el.clientHeight*0.5}))
              .sort((a,b) => b.score-a.score);
            candidates[0]?.el.scrollBy({top: Math.max(450, candidates[0].el.clientHeight * 0.7), behavior:'auto'});
          }
        """)
        print(f"[滚动] 正在寻找{label} {attempt + 1}/{attempts}")
        await page.wait_for_timeout(450)
    raise RuntimeError(f"滚动后仍未找到：{label}")


async def visible_dialog(page: Page) -> Locator:
    dialogs = page.get_by_role("dialog")
    for index in range(await dialogs.count() - 1, -1, -1):
        dialog = dialogs.nth(index)
        if await dialog.is_visible():
            return dialog
    return page.locator("body")


async def click_modal_button(page: Page, name: str, timeout: int = 120_000) -> None:
    print(f"[等待] 弹窗按钮可点击：{name}")
    deadline = asyncio.get_running_loop().time() + timeout / 1000
    while asyncio.get_running_loop().time() < deadline:
        await checkpoint()
        scope = await visible_dialog(page)
        buttons = scope.get_by_role("button", name=name, exact=True)
        for index in range(await buttons.count() - 1, -1, -1):
            button = buttons.nth(index)
            try:
                if await button.is_visible() and await button.is_enabled():
                    await button.click()
                    return
            except Exception:
                pass
        await page.wait_for_timeout(500)
    raise RuntimeError(f"等待超时：弹窗中的{name}仍不可点击")


async def choose_public_page_identity(page: Page, field_pattern: str) -> None:
    opener = page.get_by_role("combobox", name=re.compile(field_pattern)).first
    try:
        current = " ".join(filter(None, [await opener.get_attribute("aria-label"), await opener.inner_text()]))
    except Exception:
        return
    if "使用 Facebook 公共主页" in current:
        print(f"[跳过] {field_pattern}已经使用 Facebook 公共主页")
        return
    await opener.click()
    await page.get_by_role("option", name="使用 Facebook 公共主页", exact=True).last.click()


async def scroll_editor_to_top(page: Page) -> None:
    await page.evaluate("""
      () => {
        const candidates = [...document.querySelectorAll('div,main,section')]
          .filter(el => {
            const s = getComputedStyle(el), r = el.getBoundingClientRect();
            return el.scrollHeight > el.clientHeight + 100 &&
              ['auto','scroll','overlay'].includes(s.overflowY) &&
              r.width >= 400 && r.height >= 300 &&
              r.left < innerWidth * 0.7 && r.right > innerWidth * 0.2;
          })
          .map(el => ({el, score: (el.scrollHeight-el.clientHeight) + el.clientHeight*0.5}))
          .sort((a,b) => b.score-a.score);
        candidates[0]?.el.scrollTo({top: 0, behavior: 'auto'});
      }
    """)
    await page.wait_for_timeout(500)


async def ad_name_input(page: Page) -> Locator:
    return await first_visible(
        page.locator('input[placeholder="请在这里输入广告名称..."]'),
        page.locator('input[placeholder*="广告名称"]'),
        page.locator('input[aria-label*="广告名称"]'),
        timeout=30_000,
    )


async def set_ad_name(page: Page, desired_name: str, kind: str) -> None:
    """填写并回读广告名称，避免 Meta 重渲染后悄悄恢复旧值。"""
    for attempt in range(1, 4):
        await checkpoint()
        await scroll_editor_to_top(page)
        field = await ad_name_input(page)
        await field.fill(desired_name, timeout=30_000)
        # blur 会触发 Meta 保存；用键盘发送，避免重渲染后旧 Locator 失效。
        await page.keyboard.press("Tab")
        await page.wait_for_timeout(800)

        try:
            saved_value = (await (await ad_name_input(page)).input_value()).strip()
        except Exception:
            saved_value = ""
        if saved_value == desired_name:
            print(f"[执行] {kind}重命名并确认：{desired_name}")
            return
        print(
            f"[重试] {kind}名称未保存（第 {attempt}/3 次，当前值={saved_value or '空'}）"
        )

    raise RuntimeError(f"{kind}重命名失败：页面未保留名称 {desired_name}")


async def click_named_ad_row(page: Page, ad_name: str) -> None:
    rows = page.get_by_role("rowheader", name="广告", exact=True)
    exact_text = re.compile(rf"^\s*{re.escape(ad_name)}(?:\s|$)")
    for index in range(await rows.count()):
        row = rows.nth(index)
        try:
            if await row.is_visible() and exact_text.search(await row.inner_text()):
                print(f"[执行] 选中当前广告：{ad_name}")
                await row.click()
                return
        except Exception:
            pass
    if await rows.count():
        print(f"[回退] 未按名称找到广告 {ad_name}，点击当前列表最后一个可见广告")
        for index in range(await rows.count() - 1, -1, -1):
            if await rows.nth(index).is_visible():
                await rows.nth(index).click()
                return
    raise RuntimeError(f"未找到要复制的广告行：{ad_name}")


async def confirm_copy_dialog_if_present(page: Page) -> None:
    try:
        dialog = page.get_by_role("dialog").filter(has_text=re.compile("复制.*广告|复制 广告")).last
        await dialog.wait_for(state="visible", timeout=2_500)
    except PlaywrightTimeoutError:
        return
    checkbox = dialog.get_by_role("checkbox", name=re.compile("添加视频"))
    if await checkbox.count() and await checkbox.first.is_checked():
        await checkbox.first.uncheck()
    await dialog.get_by_role("button", name="复制", exact=True).click()
    print("[执行] 已确认快速复制")


async def duplicate_current_ad(page: Page, current_name: str) -> None:
    await checkpoint()
    await click_named_ad_row(page, current_name)
    await page.wait_for_timeout(300)
    print(f"[执行] Ctrl+D 快速复制广告：{current_name}")
    await page.keyboard.press("Control+d")
    await confirm_copy_dialog_if_present(page)

    # Facebook 完成复制后会自动进入副本；这里只等待编辑器变化，不再点击副本行。
    deadline = asyncio.get_running_loop().time() + 120
    while asyncio.get_running_loop().time() < deadline:
        await checkpoint()
        await scroll_editor_to_top(page)
        try:
            field = await ad_name_input(page)
            value = (await field.input_value()).strip()
            if value and value != current_name and ("副本" in value or current_name in value):
                print(f"[就绪] 已自动进入复制副本：{value}")
                return
        except Exception:
            pass
        await page.wait_for_timeout(800)
    raise RuntimeError("快速复制等待超时：未检测到自动进入的新副本")


async def ensure_uploaded_asset_selected(
    page: Page, image_path: Path, upload_timeout_ms: int
) -> None:
    deadline = asyncio.get_running_loop().time() + upload_timeout_ms / 1000
    selected = False
    image_name = re.compile(rf"^{re.escape(image_path.name)}(?:\s|$)")
    while asyncio.get_running_loop().time() < deadline:
        await checkpoint()
        scope = await visible_dialog(page)
        next_buttons = scope.get_by_role("button", name="下一页", exact=True)
        for index in range(await next_buttons.count() - 1, -1, -1):
            button = next_buttons.nth(index)
            try:
                if await button.is_visible() and await button.is_enabled():
                    return
            except Exception:
                pass

        if not selected:
            cards = scope.get_by_role("button", name=image_name)
            for index in range(await cards.count()):
                card = cards.nth(index)
                try:
                    if await card.is_visible():
                        print(f"[素材] 选中已上传图片：{image_path.name}")
                        await card.click(timeout=30_000)
                        selected = True
                        break
                except Exception:
                    continue
        await page.wait_for_timeout(500)
    raise RuntimeError(f"上传后未能选中素材或下一页未启用：{image_path.name}")


async def upload_one_image(page: Page, image_path: Path, upload_timeout_ms: int) -> None:
    upload = await first_visible(page.get_by_role("button", name="上传", exact=True), timeout=30_000)
    print(f"[上传] {image_path}")
    try:
        async with page.expect_file_chooser(timeout=10_000) as chooser_info:
            await upload.click()
        chooser = await chooser_info.value
        await chooser.set_files(str(image_path))
    except PlaywrightTimeoutError:
        file_input = page.locator('input[type="file"]').last
        if await file_input.count() == 0:
            raise RuntimeError("点击上传后没有出现文件选择器")
        await file_input.set_input_files(str(image_path))
    await ensure_uploaded_asset_selected(page, image_path, upload_timeout_ms)
    await click_modal_button(page, "下一页", timeout=upload_timeout_ms)


async def primary_text_input(page: Page) -> Locator:
    """兼容新版创意向导文本框与旧版“正文（1/5）”富文本编辑器。"""
    scope = await visible_dialog(page)
    try:
        return await first_visible(
            scope.get_by_role("combobox", name="向大家介绍广告内容", exact=True),
            scope.locator('[role="combobox"][contenteditable="true"][aria-label="向大家介绍广告内容"]'),
            scope.get_by_role("textbox", name=re.compile(r"^正文")),
            scope.get_by_placeholder("向大家介绍广告内容", exact=True),
            scope.locator('textarea[placeholder*="介绍广告"]'),
            scope.locator('[contenteditable="true"][aria-label*="正文"]'),
            timeout=5_000,
        )
    except PlaywrightTimeoutError:
        pass

    # 素材确认后的“下一页”有时只关闭内层素材选择器，父向导可能仍停在
    # “创意设置”或“素材”。如果已出现文案页标志，只等待控件渲染，绝不继续
    # 点击“下一页”，否则会在 Meta 加载较慢时直接越过文案步骤。
    copy_step_markers = (
        scope.get_by_role("heading", name="文案", exact=True),
        scope.locator('[aria-current="step"]', has_text="文案"),
        scope.locator('input[placeholder="输入简短标题"]'),
    )
    copy_step_visible = False
    for marker in copy_step_markers:
        try:
            if await marker.first.is_visible(timeout=250):
                copy_step_visible = True
                break
        except Exception:
            pass

    if copy_step_visible:
        print("[等待] 已到文案页，等待正文输入框完成渲染")
        return await first_visible(
            scope.get_by_role("combobox", name="向大家介绍广告内容", exact=True),
            scope.locator('[role="combobox"][contenteditable="true"][aria-label="向大家介绍广告内容"]'),
            scope.get_by_role("textbox", name=re.compile(r"^正文")),
            scope.get_by_placeholder("向大家介绍广告内容", exact=True),
            scope.locator('textarea[placeholder*="介绍广告"]'),
            scope.locator('[contenteditable="true"][aria-label*="正文"]'),
            timeout=60_000,
        )

    old_labels = page.get_by_text(re.compile(r"^正文（\d+/5）"))
    old_copy_visible = False
    try:
        old_copy_visible = await old_labels.count() > 0 and await old_labels.first.is_visible()
    except Exception:
        pass

    if not old_copy_visible:
        # 内层素材选择器关闭后，最多只允许父向导前进一次。之后宁可明确失败，
        # 也不能盲点多次“下一页”而跳过正文与标题。
        print("[导航] 从素材页进入文案页（安全模式：只前进一步）")
        await click_modal_button(page, "下一页", timeout=60_000)
        await page.wait_for_timeout(800)
        scope = await visible_dialog(page)
        try:
            return await first_visible(
                scope.get_by_role("combobox", name="向大家介绍广告内容", exact=True),
                scope.locator('[role="combobox"][contenteditable="true"][aria-label="向大家介绍广告内容"]'),
                scope.get_by_role("textbox", name=re.compile(r"^正文")),
                scope.get_by_placeholder("向大家介绍广告内容", exact=True),
                scope.locator('textarea[placeholder*="介绍广告"]'),
                scope.locator('[contenteditable="true"][aria-label*="正文"]'),
                timeout=60_000,
            )
        except PlaywrightTimeoutError as exc:
            raise RuntimeError(
                "已从素材页前进一步，但 60 秒内未出现正文输入框；已停止以避免跳过文案"
            ) from exc

    # 旧版编辑器：空白状态下 combobox 没有名称，必须先点击“正文（1/5）”行激活。
    labels = page.get_by_text(re.compile(r"^正文（\d+/5）"))
    label = await scroll_until_visible(page, labels, "正文输入区域", attempts=20)
    await label.click(timeout=30_000)
    await page.wait_for_timeout(200)

    focused = page.locator(":focus")
    try:
        if await focused.count() and await focused.first.is_visible():
            role = await focused.first.get_attribute("role")
            editable = await focused.first.get_attribute("contenteditable")
            if role == "combobox" or editable == "true":
                return focused.first
    except Exception:
        pass

    # Facebook 可能把可点击行和实际编辑器分成相邻节点；优先在正文行附近查找。
    nearby = label.locator(
        "xpath=ancestor::*[.//*[@role='combobox']][1]//*[@role='combobox']"
    )
    try:
        if await nearby.count() and await nearby.first.is_visible():
            return nearby.first
    except Exception:
        pass

    # 最后降级：只接受祖先文本明确包含“正文”的可见 combobox，避免误选行动号召。
    candidates = page.locator('div[role="combobox"]')
    for index in range(await candidates.count()):
        candidate = candidates.nth(index)
        try:
            if not await candidate.is_visible():
                continue
            belongs_to_primary_text = await candidate.evaluate("""
                element => {
                    let node = element;
                    for (let depth = 0; node && depth < 10; depth += 1, node = node.parentElement) {
                        const text = (node.innerText || '').replace(/\\s+/g, ' ').trim();
                        if (text.includes('正文') && text.length < 1200) return true;
                    }
                    return false;
                }
            """)
            if belongs_to_primary_text:
                return candidate
        except Exception:
            continue

    raise RuntimeError("已找到正文区域，但未能激活正文富文本输入框")


async def fill_ad_copy(page: Page, config: dict) -> None:
    primary_text = config.get("primary_text", "").strip()
    headline = config.get("headline", "").strip()
    if not primary_text:
        raise RuntimeError("config.json 缺少广告正文 primary_text")
    if not headline:
        raise RuntimeError("config.json 缺少广告标题 headline")

    await checkpoint()
    body = await primary_text_input(page)
    await body.scroll_into_view_if_needed(timeout=30_000)
    await body.fill(primary_text, timeout=30_000)
    # 正文写入后 Meta 会改变该节点的可访问名称，不能再通过旧 Locator 重新解析。
    # fill 后焦点仍在正文编辑器，直接向当前焦点发送 Tab。
    await page.keyboard.press("Tab")
    print("[执行] 已填写广告正文")

    title = await first_visible(
        page.get_by_role("textbox", name="广告标题", exact=True),
        page.locator('input[placeholder="输入简短标题"]'),
        timeout=30_000,
    )
    await title.scroll_into_view_if_needed(timeout=30_000)
    await title.fill(headline, timeout=30_000)
    await page.keyboard.press("Tab")
    print(f"[执行] 已填写广告标题：{headline}")


async def replace_duplicate_creative(page: Page, config: dict, image_path: Path) -> None:
    new_name = image_path.stem
    diagnostic_step("replace-duplicate-creative", f"替换副本素材并填写文案：{image_path.name}", safe_to_retry=False)
    await set_ad_name(page, new_name, "副本")

    remove = await scroll_until_visible(
        page,
        page.get_by_role("button", name=re.compile("移除素材")),
        "移除素材按钮",
        attempts=30,
    )
    await remove.click()

    setup = await scroll_until_visible(page, page.get_by_role("button", name="设置创意", exact=True), "设置创意")
    await setup.click()
    await page.get_by_role("menuitem", name="图片广告", exact=True).click()
    await click_modal_button(page, "下一页", timeout=30_000)
    await upload_one_image(page, image_path, config.get("upload_timeout_ms", 180_000))
    await fill_ad_copy(page, config)

    # 快速复制会继承行动号召；已经是“玩游戏”时不再打开下拉框。
    print(f"[跳过] 副本继承行动号召：{config['call_to_action']}")
    await click_modal_button(page, "下一页", timeout=60_000)
    await click_modal_button(page, "下一页", timeout=60_000)
    await click_modal_button(page, "完成", timeout=60_000)
    print(f"[完成] 副本广告 {new_name} 已替换素材")


async def create_first_ad(page: Page, config: dict, image_path: Path) -> None:
    ad_name = image_path.stem
    diagnostic_step("create-first-ad", f"创建第一条广告草稿：{ad_name}", safe_to_retry=False)
    print(f"[阶段] 创建第一条广告：名称={ad_name}，图片={image_path.name}")
    await click(page, "广告", page.get_by_role("rowheader", name="广告", exact=True))

    await set_ad_name(page, ad_name, "第一条广告")

    await choose_public_page_identity(page, "Instagram 主页")
    await choose_public_page_identity(page, "Threads 主页选择工具")

    website = await scroll_until_visible(
        page,
        page.get_by_role("textbox", name="网址", exact=True),
        "网址输入框",
    )
    await website.fill(config["destination_url"])
    await website.press("Tab")

    setup = await scroll_until_visible(page, page.get_by_role("button", name="设置创意", exact=True), "设置创意")
    await setup.click()
    await page.get_by_role("menuitem", name="图片广告", exact=True).click()
    await click_modal_button(page, "下一页", timeout=30_000)

    # 图片上传和服务端处理结束后，“下一页”才会启用。
    await upload_one_image(page, image_path, config.get("upload_timeout_ms", 180_000))
    await fill_ad_copy(page, config)

    cta = page.get_by_role("combobox", name=re.compile("请选择一项|行动号召|玩游戏")).last
    try:
        current_cta = " ".join(filter(None, [await cta.get_attribute("aria-label"), await cta.inner_text()]))
    except Exception:
        current_cta = ""
    if config["call_to_action"] not in current_cta:
        await cta.click()
        option = page.get_by_role("option", name=config["call_to_action"], exact=True)
        try:
            await option.scroll_into_view_if_needed(timeout=5_000)
        except Exception:
            pass
        await option.click(timeout=30_000)
    else:
        print(f"[跳过] 行动号召已经是：{config['call_to_action']}")

    await click_modal_button(page, "下一页", timeout=60_000)
    await click_modal_button(page, "下一页", timeout=60_000)
    await click_modal_button(page, "完成", timeout=60_000)
    print(f"[完成] 第一条广告 {ad_name} 已设置")


async def run(config: dict) -> None:
    global CONTROL, POPUP_GUARD, DIAGNOSTICS
    global SCREENSHOTS
    runtime_dir = Path(config.get("runtime_dir", ROOT)).resolve()
    SCREENSHOTS = runtime_dir / "screenshots"
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    DIAGNOSTICS = DiagnosticRecorder(runtime_dir / "diagnostics", config)
    async with async_playwright() as pw:
        connection_mode = config.get("connection_mode", "cdp")
        browser = None
        owns_context = connection_mode != "cdp"
        if connection_mode == "cdp":
            try:
                browser = await pw.chromium.connect_over_cdp(config.get("cdp_url", "http://127.0.0.1:9222"))
            except Exception as exc:
                raise RuntimeError("未找到常驻 Chromium。请先运行：python start_browser.py") from exc
            if not browser.contexts:
                raise RuntimeError("常驻 Chromium 中没有可用的浏览器上下文")
            context = browser.contexts[0]
            ads_pages = [item for item in context.pages if "adsmanager.facebook.com" in item.url]
            page = ads_pages[-1] if ads_pages else (context.pages[-1] if context.pages else await context.new_page())
            print(f"[接管] 已连接常驻 Chromium：{page.url}")
        else:
            context = await pw.chromium.launch_persistent_context(
                user_data_dir=str(ROOT / config.get("profile_dir", "browser-profile")),
                headless=False,
                locale="zh-CN",
                slow_mo=config.get("slow_mo_ms", 700),
                args=[f"--window-size={config.get('viewport_width', 1600)},{config.get('viewport_height', 900)}"],
                viewport={"width": config.get("viewport_width", 1600), "height": config.get("viewport_height", 900)},
            )
            page = context.pages[0] if context.pages else await context.new_page()
        page.set_default_timeout(config.get("timeout_ms", 30_000))
        DIAGNOSTICS.attach(page)
        POPUP_GUARD = PopupGuard(page) if config.get("popup_guard_enabled", True) else None
        try:
            diagnostic_step("prepare-page", "准备广告管理页面")
            if "adsmanager.facebook.com" not in page.url:
                await page.goto(config["start_url"], wait_until="domcontentloaded", timeout=90_000)
            if config.get("manual_start", True) and not config.get("control_file"):
                await asyncio.to_thread(input, "手动准备模式：请登录并进入测试页面，准备好后在这里按 Enter 开始：")
                print("[信号] 已收到本地开始指令")
            elif config.get("manual_start", True):
                print("[任务中心] 已确认实例就绪，跳过手动 Enter 确认。")
            CONTROL = RunControl(Path(config["control_file"]) if config.get("control_file") else None)
            command_task = asyncio.create_task(CONTROL.command_loop())
            print("正在确认广告管理页面，最长等待 10 分钟。")
            create_ready = page.get_by_role("button", name="创建", exact=True)
            await create_ready.wait_for(state="visible", timeout=600_000)
            print("[就绪] 已检测到广告管理页面，3 秒后开始执行。")
            await page.wait_for_timeout(3_000)

            await click(page, "创建", page.get_by_role("button", name="创建", exact=True), page.get_by_text("创建", exact=True))
            await click(page, "新建广告系列", page.get_by_role("tab", name="新建广告系列", exact=True))
            await click(page, "销量", page.get_by_role("gridcell", name="销量", exact=True), page.get_by_text("销量", exact=True))
            await click(page, "继续", page.get_by_role("button", name="继续", exact=True))

            await click(page, "广告组", page.get_by_role("rowheader", name="广告组", exact=True), page.get_by_text(re.compile("新销量广告组")))

            diagnostic_step("configure-ad-set", "设置广告组转化位置、数据集、转化事件和地区")
            conversion = page.get_by_role("combobox", name=re.compile("转化发生位置"))
            try:
                current_conversion = " ".join(filter(None, [await conversion.get_attribute("aria-label"), await conversion.inner_text()]))
            except Exception:
                current_conversion = ""
            if "网站" not in current_conversion or "网站和通话" in current_conversion:
                await conversion.click()
                await click(page, "单位置", page.get_by_role("button", name=re.compile("^单位置")))
                await click(page, "网站", page.get_by_role("gridcell", name="网站", exact=True), page.get_by_text("网站", exact=True))
            else:
                print("[跳过] 转化发生位置已经是网站")

            await ensure_dataset(page, config["dataset"])

            await choose_conversion_event(page, config["conversion_event"])

            region_summary = await find_region_summary(page)
            await region_summary.scroll_into_view_if_needed()
            await region_summary.click()
            search = page.get_by_role("combobox", name="搜索地区", exact=True)
            await search.wait_for(state="visible", timeout=30_000)
            await search.fill(config["location"])
            option = page.get_by_role("option", name=re.compile(rf"^{re.escape(config['location'])}(?:\s|$)"))
            try:
                await option.first.click(timeout=15_000)
            except PlaywrightTimeoutError:
                await search.press("Enter")
            await page.wait_for_timeout(800)
            await remove_default_location(page)

            images = numbered_images(config["image_folder"])
            print("[图片顺序] " + ", ".join(path.name for path in images))
            await create_first_ad(page, config, images[0])
            current_name = images[0].stem
            for image_path in images[1:]:
                await duplicate_current_ad(page, current_name)
                await replace_duplicate_creative(page, config, image_path)
                current_name = image_path.stem

            print("流程执行完成。浏览器保持打开，方便检查结果。")
            if owns_context and config.get("keep_browser_open", True):
                print("Chromium 将保持打开；需要结束时请手动关闭浏览器或在此按 Ctrl+C。")
                await asyncio.Event().wait()
            elif not owns_context:
                print("任务脚本已与 Chromium 断开；浏览器和登录状态继续保持。")
        except Exception as exc:
            try:
                bundle = await DIAGNOSTICS.write_failure(page, exc)
                print(f"[失败] {exc}\n标准诊断包：{bundle}")
            except Exception as diagnostic_exc:
                print(f"[失败] {exc}\n[诊断包生成失败] {diagnostic_exc}")
            raise
        finally:
            if 'command_task' in locals():
                command_task.cancel()
            if owns_context and not config.get("keep_browser_open", True):
                await context.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="根据网页操作记录生成的 Facebook 广告创建脚本")
    default_config = ROOT / "config.local.json" if (ROOT / "config.local.json").exists() else ROOT / "config.json"
    parser.add_argument("--config", default=str(default_config))
    parser.add_argument("--instance", help="通用浏览器实例 ID 或唯一名称")
    parser.add_argument("--control-file", help="任务中心写入 p/r/q 命令的控制文件")
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.instance:
        from automation_runtime.instances import get_instance, runtime_root

        instance = get_instance(args.instance)
        config["cdp_url"] = instance.cdp_url
        config["runtime_dir"] = str(runtime_root() / "runs" / "facebook_ads" / instance.id)
        config["instance_id"] = instance.id
    if args.control_file:
        config["control_file"] = args.control_file
    missing = [key for key in ("primary_text", "headline") if not str(config.get(key, "")).strip()]
    if missing:
        raise SystemExit(f"配置缺少必填字段：{', '.join(missing)}。请运行重新配置.cmd。")
    asyncio.run(run(config))


if __name__ == "__main__":
    main()
