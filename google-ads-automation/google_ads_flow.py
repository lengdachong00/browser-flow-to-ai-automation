import argparse
import asyncio
import json
import msvcrt
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Locator, Page, TimeoutError as PlaywrightTimeoutError, async_playwright

from diagnostics import DiagnosticRecorder


ROOT = Path(__file__).resolve().parent
CONTROL = None
DIAGNOSTICS = None

DANGEROUS_ACTIONS = {
    "publish",
    "budget_confirmation",
    "payment",
    "delete_existing_campaign_or_draft",
    "account_verification",
}


def validate_recording_document(document: dict) -> list[str]:
    """Validate the capture envelope without replaying raw browser events."""
    errors = []
    if document.get("format") != "business-web-flow-capture":
        errors.append("format 必须为 business-web-flow-capture")
    if document.get("version") not in (2, 3, 4):
        errors.append("version 必须为 2、3 或 4")
    if not isinstance(document.get("steps"), list) or not document.get("steps"):
        errors.append("steps 必须是非空数组")
    return errors


def bounded_dataset(config: dict) -> list[dict]:
    """Return a finite task list; this recording represents one campaign by default."""
    dataset = config.get("dataset") or [{}]
    if not isinstance(dataset, list):
        raise ValueError("dataset 必须是数组")
    max_items = int(config.get("max_items", 1))
    if max_items < 1:
        raise ValueError("max_items 必须至少为 1")
    return dataset[:max_items]


def require_human_confirmation(action: str, *, confirmed: bool = False) -> None:
    """Fail closed for actions outside this recording's draft-only boundary."""
    if action in DANGEROUS_ACTIONS and not confirmed:
        raise RuntimeError(f"危险动作必须由人工明确确认：{action}")


def language_state_satisfied(state: dict) -> bool:
    return bool(state.get("targetSelected") and not state.get("englishSelected") and not state.get("expanded"))


async def language_authoritative_state(language_card: Locator, search: Locator, desired: str) -> dict:
    selected_chip = language_card.get_by_role("button", name=re.compile(rf"移除.*{re.escape(desired)}"))
    english_chip = language_card.get_by_role("button", name=re.compile(r"移除英语"))
    try:
        expanded = await search.get_attribute("aria-expanded") == "true" and await search.is_visible()
    except Exception:
        expanded = False
    return {
        "targetSelected": bool(await selected_chip.count() and await selected_chip.first.is_visible()),
        "englishSelected": bool(await english_chip.count() and await english_chip.first.is_visible()),
        "expanded": expanded,
    }

REPOSITORY_ROOT = ROOT.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))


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
            raise RuntimeError("用户请求安全停止")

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
        print("控制命令：p + Enter 暂停，r + Enter 继续，q + Enter 安全停止。")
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


def diagnostic_step(step_id: str, goal: str, *, safe_to_retry: bool = True) -> None:
    if DIAGNOSTICS:
        DIAGNOSTICS.step(step_id, goal, safe_to_retry=safe_to_retry)


def is_browser_internal_page(url: str) -> bool:
    return str(url or "").startswith(("chrome://", "edge://", "about:"))


async def open_google_ads_page(context, config: dict) -> Page:
    """避开首次启动时会被 Chromium 自动关闭/替换的 chrome://intro 标签页。"""
    diagnostic_step("startup:navigate", "打开 Google Ads 广告系列页面")
    ads_pages = [item for item in context.pages if "ads.google.com" in item.url and not item.is_closed()]
    page = ads_pages[-1] if ads_pages else None
    if page is None:
        reusable = [item for item in context.pages if not item.is_closed() and not is_browser_internal_page(item.url)]
        page = reusable[-1] if reusable else await context.new_page()

    for attempt in range(2):
        DIAGNOSTICS.attach(page)
        try:
            target_path = urlsplit(config["start_url"]).path.rstrip("/")
            current_path = urlsplit(page.url).path.rstrip("/")
            if "ads.google.com" not in page.url or current_path != target_path:
                print(f"[导航] 当前页面不是广告系列入口，正在打开：{config['start_url']}")
                await page.goto(config["start_url"], wait_until="domcontentloaded", timeout=90_000)
            return page
        except Exception as exc:
            # Google/Chromium 可能在首次启动时用新标签替换欢迎页；先接回已出现的目标页。
            await asyncio.sleep(1)
            ads_pages = [item for item in context.pages if "ads.google.com" in item.url and not item.is_closed()]
            if ads_pages:
                print("[恢复] 首次标签页被替换，已接回 Google Ads 页面。")
                page = ads_pages[-1]
                DIAGNOSTICS.attach(page)
                return page
            if attempt == 0 and (page.is_closed() or "ERR_ABORTED" in str(exc)):
                print("[恢复] 首次导航标签页被关闭，改用新标签页重试一次。")
                page = await context.new_page()
                continue
            raise
    raise RuntimeError("无法打开 Google Ads 页面")


async def first_visible(*locators: Locator, timeout: int = 30_000) -> Locator:
    deadline = asyncio.get_running_loop().time() + timeout / 1000
    while asyncio.get_running_loop().time() < deadline:
        await checkpoint()
        for locator in locators:
            try:
                # Google Ads 常保留隐藏的旧视图/重复文案；不能只检查第一个匹配项。
                count = await locator.count()
                for index in range(min(count, 30)):
                    candidate = locator.nth(index)
                    if await candidate.is_visible(timeout=250):
                        return candidate
            except Exception:
                pass
        await asyncio.sleep(0.2)
    raise PlaywrightTimeoutError("未找到可见的目标元素")


async def click(label: str, *locators: Locator, safe_to_retry: bool = True) -> None:
    diagnostic_step(f"click:{label}", f"点击“{label}”", safe_to_retry=safe_to_retry)
    target = await first_visible(*locators)
    await target.scroll_into_view_if_needed()
    if not await target.is_enabled():
        raise RuntimeError(f"目标按钮不可用：{label}")
    print(f"[执行] {label}")
    await target.click()


async def fill_if_needed(locator: Locator, value: str, label: str) -> None:
    diagnostic_step(f"fill:{label}", f"填写“{label}”")
    field = await first_visible(locator)
    current = await field.input_value()
    if current.strip() == value.strip():
        print(f"[跳过] {label}已经符合配置")
        return
    await field.fill(value)
    if (await field.input_value()).strip() != value.strip():
        raise RuntimeError(f"填写后校验失败：{label}")


async def wait_for_stage(page: Page, pattern: str, label: str, timeout: int = 90_000) -> None:
    diagnostic_step(f"stage:{label}", f"等待阶段：{label}")
    marker = page.get_by_text(re.compile(pattern), exact=False)
    await first_visible(marker, timeout=timeout)
    print(f"[阶段] 已进入：{label}")


async def report_account_status(page: Page) -> None:
    """记录账号状态；草稿创建可继续，绝不自动处理账号状态。"""
    diagnostic_step("account-status", "检查 Google Ads 账号状态", safe_to_retry=False)
    statuses = page.get_by_role("status")
    messages = []
    for index in range(await statuses.count()):
        status = statuses.nth(index)
        try:
            if await status.is_visible():
                messages.append((await status.inner_text()).strip())
        except Exception:
            continue
    summary = " ".join(messages)
    if any(marker in summary for marker in ("账号无效", "账号已被撤销", "账户已被撤销")):
        print("[警告] Google Ads 账号当前无效或已被撤销；可继续创建草稿，但投放/发布需人工处理账号状态。")


async def choose_goal(page: Page, config: dict) -> None:
    diagnostic_step("recording:1-12", "创建潜在客户搜索广告系列", safe_to_retry=False)
    await click("创建", page.get_by_role("button", name="创建", exact=True), safe_to_retry=False)
    create_menu = page.locator('[role="menu"]').filter(
        has_text=re.compile(r"广告系列.*广告组.*搜索广告关键字.*转化操作", re.S)
    )
    await click(
        "广告系列",
        create_menu.get_by_role("menuitem", name="广告系列", exact=True),
        safe_to_retry=False,
    )
    await wait_for_stage(page, r"您的广告系列目标是什么|选择您的目标", "广告系列目标", timeout=30_000)
    await click(
        "潜在客户",
        page.get_by_role("tab", name=re.compile(r"^潜在客户|潜在客户.*鼓励用户")),
        page.get_by_text("潜在客户", exact=True),
    )

    # 这是录制中的既定步骤；仅在配置显式预授权时执行，避免新配置误删目标。
    contact_row_locator = page.get_by_role("row").filter(has_text=re.compile(r"联系人"))
    if await contact_row_locator.count() and await contact_row_locator.first.is_visible():
        if not config.get("allow_remove_contact_goal", False):
            raise RuntimeError("检测到“联系人”转化目标；如确认这是录制中的既定动作，请在配置中设置 allow_remove_contact_goal: true")
        diagnostic_step("remove-contact-goal", "按配置移除联系人转化目标", safe_to_retry=False)
        # 页面中每个转化目标行都有同名的“查看目标选项”按钮；必须限定到“联系人”行。
        contact_row = await first_visible(contact_row_locator, timeout=30_000)
        await click(
            "查看联系人目标选项",
            contact_row.get_by_role("button", name="查看目标选项", exact=True),
            safe_to_retry=False,
        )
        await click(
            "移除联系人目标",
            page.get_by_role("menuitem", name=re.compile(r"移除.*联系人.*目标")),
            safe_to_retry=False,
        )
        confirmation_dialog = page.get_by_role("dialog", name=re.compile(r"要移除此目标"))
        await click(
            "确认移除联系人目标",
            confirmation_dialog.get_by_role("button", name="移除", exact=True),
            safe_to_retry=False,
        )

    await click("继续选择广告类型", page.get_by_role("button", name="继续执行下一步", exact=True))
    await click(
        "搜索广告",
        page.get_by_role("tab", name=re.compile(r"^搜索|搜索.*文字广告")),
        page.get_by_text("搜索", exact=True),
    )


async def choose_campaign_draft_mode(page: Page, config: dict) -> None:
    """处理 Google 在广告类型之后插入的“现有草稿”分支。"""
    chooser = page.get_by_role("heading", name=re.compile(r"从现有广告系列草稿继续"))
    try:
        await first_visible(chooser, timeout=3_000)
    except PlaywrightTimeoutError:
        return

    mode = str(config.get("campaign_draft_mode", "new")).strip().lower()
    if mode != "new":
        raise RuntimeError("检测到现有广告系列草稿；当前脚本只允许 campaign_draft_mode=new，以避免误改既有草稿")

    diagnostic_step("draft-mode:new", "选择制作新的广告系列，而非继续既有草稿", safe_to_retry=False)
    new_campaign = page.get_by_role("radio", name="制作新的广告系列", exact=True)
    selected = False
    try:
        selected = await new_campaign.is_checked()
    except Exception:
        selected = (await new_campaign.get_attribute("aria-checked")) == "true"
    if not selected:
        await click("制作新的广告系列", new_campaign, safe_to_retry=False)
    await click(
        "继续创建新广告系列",
        page.get_by_role("button", name="继续执行下一步", exact=True),
        safe_to_retry=False,
    )
    print("[阶段] 已选择制作新的广告系列，等待广告系列信息表单。")


async def configure_campaign_identity(page: Page, config: dict) -> None:
    diagnostic_step("recording:13-23", "填写广告系列名称、网站和出价目标", safe_to_retry=False)
    campaign_name_candidates = (
        page.get_by_role("textbox", name=re.compile(r"广告系列名称")),
        page.get_by_label(re.compile(r"广告系列名称")),
    )
    try:
        campaign_name = await first_visible(*campaign_name_candidates, timeout=3_000)
    except PlaywrightTimeoutError:
        # 选择“制作新的广告系列”后，Google 有时会恢复到草稿的“出价”页；
        # 通过左侧搜索步骤返回可编辑的名称/网站表单，再继续后续流程。
        bid_stage = page.get_by_role("heading", name="出价", exact=True)
        if await bid_stage.count() and await bid_stage.first.is_visible():
            diagnostic_step("draft-recovery:search", "从已恢复的草稿返回搜索信息页", safe_to_retry=False)
            await click(
                "返回搜索信息页",
                page.get_by_role("link", name="搜索", exact=True),
                safe_to_retry=False,
            )
        campaign_name = await first_visible(*campaign_name_candidates, timeout=60_000)
    await fill_if_needed(campaign_name, config["campaign_name"], "广告系列名称")

    website_candidates = (
        page.get_by_role("textbox", name=re.compile(r"商家网站|网站")),
        page.get_by_label(re.compile(r"商家网站|网站")),
    )
    try:
        website = await first_visible(*website_candidates, timeout=3_000)
    except PlaywrightTimeoutError:
        # Google 的新版界面会先要求选择达成方式；选“网站访问次数”后才显示网站输入框。
        website_goal = await first_visible(
            page.get_by_role("checkbox", name="网站访问次数", exact=True),
            timeout=15_000,
        )
        try:
            selected = await website_goal.is_checked()
        except Exception:
            selected = (await website_goal.get_attribute("aria-checked")) == "true"
        if not selected:
            await click("选择网站访问次数", website_goal, safe_to_retry=False)
        website = await first_visible(*website_candidates, timeout=30_000)
    await fill_if_needed(website, config["business_website"], "商家网站")
    await click("继续进入出价", page.get_by_role("button", name="继续执行下一步", exact=True), safe_to_retry=False)
    await wait_for_stage(page, r"您希望着重实现的目标|出价", "出价")

    combo = await first_visible(page.get_by_role("combobox", name=re.compile(r"您希望着重实现的目标")))
    text = " ".join(filter(None, [await combo.get_attribute("aria-label"), await combo.inner_text()]))
    if config["bidding_focus"] not in text:
        diagnostic_step("bidding-focus", f"选择出价目标“{config['bidding_focus']}”", safe_to_retry=False)
        await combo.click()
        await click(
            config["bidding_focus"],
            page.get_by_role("option", name=config["bidding_focus"], exact=True),
            page.get_by_text(config["bidding_focus"], exact=True),
            safe_to_retry=False,
        )
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            current_text = " ".join(filter(None, [await combo.get_attribute("aria-label"), await combo.inner_text()]))
            if config["bidding_focus"] in current_text:
                print(f"[校验] 出价目标已设为：{config['bidding_focus']}")
                break
            await asyncio.sleep(0.2)
        else:
            raise RuntimeError(f"出价目标未生效：期望“{config['bidding_focus']}”，当前为“{current_text}”")
    else:
        print(f"[跳过] 出价目标已经是：{config['bidding_focus']}")
    await click("出价下一步", page.get_by_role("button", name="下一步", exact=True))


async def configure_location_and_language(page: Page, config: dict) -> None:
    diagnostic_step("recording:24-34", "设置地理位置和语言")
    form = page.get_by_role("main")
    if config.get("disable_networks", False):
        diagnostic_step("networks:disable", "取消勾选搜索合作伙伴网络和展示广告网络", safe_to_retry=False)
        for label in ("Google 搜索合作伙伴网络（推荐）", "Google 展示广告网络（推荐）"):
            checkbox = await first_visible(page.get_by_role("checkbox", name=label, exact=True), timeout=30_000)
            try:
                selected = await checkbox.is_checked()
            except Exception:
                selected = (await checkbox.get_attribute("aria-checked")) == "true"
            if selected:
                await click(f"取消勾选{label}", checkbox, safe_to_retry=False)
            try:
                still_selected = await checkbox.is_checked()
            except Exception:
                still_selected = (await checkbox.get_attribute("aria-checked")) == "true"
            if still_selected:
                raise RuntimeError(f"取消勾选后校验失败：{label}")
            print(f"[校验] 已取消勾选：{label}")

    location_candidates = (
        form.get_by_role("combobox", name="请输入要包含或排除的地理位置", exact=True),
        form.get_by_role("combobox", name=re.compile(r"包含或排除.*地理位置|地理位置")),
    )
    location_row = form.get_by_role("row").filter(has_text=re.compile(re.escape(config["location"])))
    location_is_set = False
    try:
        await first_visible(location_row, timeout=1_000)
        location_is_set = True
    except PlaywrightTimeoutError:
        pass
    try:
        location = await first_visible(*location_candidates, timeout=3_000)
    except PlaywrightTimeoutError:
        # 新版先显示范围单选项，选择“输入其他地理位置”才出现旧版同等输入框。
        other_locations = await first_visible(
            form.get_by_role("radio", name="输入其他地理位置", exact=True),
            timeout=30_000,
        )
        try:
            selected = await other_locations.is_checked()
        except Exception:
            selected = (await other_locations.get_attribute("aria-checked")) == "true"
        if not selected:
            await click("输入其他地理位置", other_locations, safe_to_retry=False)
        location = await first_visible(*location_candidates, timeout=30_000)
    if not location_is_set:
        diagnostic_step("location:include", f"添加地理位置“{config['location']}”", safe_to_retry=False)
        if DIAGNOSTICS:
            await DIAGNOSTICS.evidence(page, "before-input", locator=location, locator_description="main > location component > combobox", expected_state={"included": True})
        await location.fill(config["location"])
        # “包括”位于搜索建议弹窗，且有多个地点；限定第一条“马来西亚 国家/地区”。
        matching_row = await first_visible(
            page.get_by_role("row").filter(has_text=re.compile(rf"^{re.escape(config['location'])}\s+国家/地区")),
            timeout=30_000,
        )
        await click(
            f"包括地理位置 {config['location']}",
            matching_row.get_by_role("button", name="包括", exact=True),
            safe_to_retry=False,
        )
        await first_visible(location_row, timeout=30_000)
        if DIAGNOSTICS:
            await DIAGNOSTICS.evidence(page, "after-include", locator=location_row, locator_description="main > included locations > matching row", authoritative_state={"included": True}, expected_state={"included": True}, result="passed")
    print(f"[校验] 地理位置已包含：{config['location']}")

    # 只读取主表单语言卡片的当前摘要；全页同名候选项/隐藏节点不能代表已选语言。
    language_heading = form.get_by_role("heading", name="语言", exact=True)
    language_card = language_heading.locator("..").locator("..")
    language_input = form.get_by_role("combobox", name="开始输入或选择一种语言", exact=True)
    initial_language_state = await language_authoritative_state(language_card, language_input, config["language"])
    if language_state_satisfied(initial_language_state):
        print(f"[跳过] 主表单语言已经包含：{config['language']}")
    else:
        diagnostic_step("language:ensure-selected-only", f"目标语言仅保留“{config['language']}”", safe_to_retry=False)
        if DIAGNOSTICS:
            await DIAGNOSTICS.evidence(page, "before", locator=language_card, locator_description="main > campaign settings > language card", authoritative_state=initial_language_state, expected_state={"targetSelected": True, "englishSelected": False, "expanded": False})
        try:
            # 已展开时绝不能再点标题，否则会把语言区收起。
            search = await first_visible(language_input, timeout=1_000)
            print("[状态] 语言设置已展开，直接选择目标语言。")
        except PlaywrightTimeoutError:
            # 仅允许操作主表单卡片，避免匹配到左侧向导导航里的“语言”。
            opener = await first_visible(language_heading.get_by_role("button", name="语言", exact=True))
            await click("展开语言设置", opener, safe_to_retry=False)
            search = await first_visible(language_input, timeout=30_000)

        # 实际可访问名称为“移除英语 英语”（录制时可见名为“英语”），以移除动作定位。
        english_chip = language_card.get_by_role("button", name=re.compile(r"移除英语"))
        if await english_chip.count() and await english_chip.first.is_visible():
            await click("移除英语", english_chip, safe_to_retry=False)
            deadline = asyncio.get_running_loop().time() + 10
            while asyncio.get_running_loop().time() < deadline:
                if not (await english_chip.count() and await english_chip.first.is_visible()):
                    break
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError("移除英语未生效")
        await search.fill(config["language"])
        await click(
            f"选择语言 {config['language']}",
            page.get_by_role("option", name=re.compile(rf"(?:check_box_outline_blank\s+)?{re.escape(config['language'])}$")),
            form.get_by_text(config["language"], exact=True),
        )
        # 语言选择器是多选控件。选中 option 后候选层不会自动关闭；录制流程
        # 也会在此处再次操作选择器容器。用 Escape 关闭当前候选层，避免依赖
        # 页面空白处的坐标，并确保后续读取的是已提交的语言标签而不是候选项。
        diagnostic_step("language:commit", f"收起语言候选列表并提交“{config['language']}”", safe_to_retry=False)
        print("[执行] 收起语言候选列表并提交选择。")
        await search.press("Escape")
        selected_chip = language_card.get_by_role(
            "button", name=re.compile(rf"移除.*{re.escape(config['language'])}")
        )
        await first_visible(selected_chip, timeout=10_000)
        final_state = await language_authoritative_state(language_card, search, config["language"])
        passed = language_state_satisfied(final_state)
        if DIAGNOSTICS:
            await DIAGNOSTICS.evidence(page, "after-commit", locator=selected_chip, locator_description="main > language card > selected language removal control", authoritative_state=final_state, expected_state={"targetSelected": True, "englishSelected": False, "expanded": False}, result="passed" if passed else "failed")
        if not passed:
            raise RuntimeError(f"语言设置未生效：权威状态={final_state}")
        print(f"[校验] 语言已设为：{config['language']}")

    # Google 在部分账户中显示此必填项；出现时统一选择“否”。
    eu_no = form.get_by_role("radio", name="否，此广告系列不包含欧盟政治广告", exact=True)
    if await eu_no.count() and await eu_no.first.is_visible():
        diagnostic_step("eu-political-ads:no", "声明广告系列不包含欧盟政治广告", safe_to_retry=False)
        try:
            selected = await eu_no.is_checked()
        except Exception:
            selected = (await eu_no.get_attribute("aria-checked")) == "true"
        if not selected:
            await click("不包含欧盟政治广告", eu_no, safe_to_retry=False)
        try:
            selected = await eu_no.is_checked()
        except Exception:
            selected = (await eu_no.get_attribute("aria-checked")) == "true"
        if not selected:
            raise RuntimeError("欧盟政治广告声明未生效：未选中“不包含欧盟政治广告”")
        print("[校验] 已声明：广告系列不包含欧盟政治广告。")
    await click("广告系列设置下一步", page.get_by_role("button", name="下一步", exact=True))


async def pass_ai_max(page: Page) -> None:
    diagnostic_step("recording:35-36", "保持当前 AI Max 设置并进入关键字和广告")
    await wait_for_stage(page, r"AI Max 搜索广告系列|AI Max", "AI Max")
    await click("AI Max 下一步", page.get_by_role("button", name="下一步", exact=True))
    await wait_for_stage(page, r"关键字和广告|广告组可帮助", "关键字和广告", timeout=120_000)
    print("[完成] 已到达本次录制片段终点；未填写关键字、广告、预算，也未发布。")


async def run(config: dict) -> None:
    global CONTROL, DIAGNOSTICS
    runtime_dir = Path(config.get("runtime_dir", ROOT)).resolve()
    DIAGNOSTICS = DiagnosticRecorder(runtime_dir / "diagnostics", config)
    async with async_playwright() as pw:
        browser = None
        context = None
        page = None
        command_task = None
        try:
            if config.get("connection_mode", "cdp") != "cdp":
                raise RuntimeError("Google Ads 脚本仅支持连接已登录的常驻 Chromium（CDP）")
            browser = await pw.chromium.connect_over_cdp(config.get("cdp_url", "http://127.0.0.1:9223"))
            if not browser.contexts:
                raise RuntimeError("常驻 Chromium 中没有可用上下文；请先运行 python start_browser.py")
            context = browser.contexts[0]
            pages = [item for item in context.pages if "ads.google.com" in item.url and not item.is_closed()]
            page = pages[-1] if pages else None
            if page is None:
                visible_pages = [item for item in context.pages if not item.is_closed()]
                page = visible_pages[-1] if visible_pages else await context.new_page()
            page.set_default_timeout(config.get("timeout_ms", 30_000))
            print(f"[连接] 已连接正式 Google Chrome：{page.url}")
            print("[提醒] 脚本运行期间请不要操作同一个浏览器窗口。")

            page = await open_google_ads_page(context, config)
            page.set_default_timeout(config.get("timeout_ms", 30_000))
            await report_account_status(page)
            if config.get("manual_start", True) and not config.get("control_file"):
                await asyncio.to_thread(input, "请确认已登录 Google Ads 并回到广告系列页面，然后按 Enter：")
            elif config.get("manual_start", True):
                print("[任务中心] 已确认实例就绪，跳过手动 Enter 确认。")

            CONTROL = RunControl(Path(config["control_file"]) if config.get("control_file") else None)
            command_task = asyncio.create_task(CONTROL.command_loop())
            ready_timeout = int(config.get("ready_timeout_ms", 90_000))
            print(f"正在等待广告系列“创建”入口，最长 {ready_timeout // 1000} 秒。")
            await first_visible(page.get_by_role("button", name="创建", exact=True), timeout=ready_timeout)

            if config.get("dry_run", True):
                diagnostic_step("dry-run-stop", "dry_run 在产生广告系列草稿前停止")
                print("[DRY RUN] 页面与“创建”入口已验证。为避免产生草稿，未执行任何录制动作。")
                return

            await choose_goal(page, config)
            await choose_campaign_draft_mode(page, config)
            await configure_campaign_identity(page, config)
            await configure_location_and_language(page, config)
            await pass_ai_max(page)
        except Exception as exc:
            if page is not None:
                try:
                    bundle = await DIAGNOSTICS.write_failure(page, exc)
                    print(f"[失败] {exc}\n标准诊断包：{bundle}")
                except Exception as diagnostic_exc:
                    print(f"[失败] {exc}\n[诊断包生成失败] {diagnostic_exc}")
            raise
        finally:
            if command_task:
                command_task.cancel()
            # CDP 模式只断开脚本，不关闭用户的常驻浏览器。


def validate_config(config: dict) -> list[str]:
    required = ("start_url", "campaign_name", "business_website", "bidding_focus", "location", "language")
    errors = [f"缺少必填配置：{key}" for key in required if not str(config.get(key, "")).strip()]
    if config.get("connection_mode", "cdp") != "cdp":
        errors.append("connection_mode 必须为 cdp")
    if str(config.get("start_url", "")) and "ads.google.com" not in str(config["start_url"]):
        errors.append("start_url 必须是 ads.google.com 页面")
    if str(config.get("campaign_draft_mode", "new")).strip().lower() not in ("new",):
        errors.append("campaign_draft_mode 当前仅支持 new")
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description="根据 JSON v4 录制生成的 Google Ads 搜索广告片段脚本")
    parser.add_argument("--config", default=str(ROOT / "google_ads_config.json"))
    parser.add_argument("--cdp-url", help="由通用浏览器实例管理器提供的 CDP 地址")
    parser.add_argument("--instance-id", help="用于隔离运行日志和诊断包的实例 ID")
    parser.add_argument("--control-file", help="任务中心写入 p/r/q 命令的控制文件")
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.cdp_url:
        config["cdp_url"] = args.cdp_url
    if args.instance_id:
        from automation_runtime.instances import runtime_root

        config["instance_id"] = args.instance_id
        config["runtime_dir"] = str(runtime_root() / "runs" / "google_ads" / args.instance_id)
    if args.control_file:
        config["control_file"] = args.control_file
    errors = validate_config(config)
    if errors:
        raise SystemExit("配置错误：\n- " + "\n- ".join(errors))
    asyncio.run(run(config))


if __name__ == "__main__":
    main()
