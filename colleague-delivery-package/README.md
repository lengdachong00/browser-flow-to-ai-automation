# Facebook 广告 Playwright 脚本（第一版）

此脚本根据 `网页操作记录-2026-08-06T08-29-46-457Z.json` 生成，并已去除误捕获的第 11 步。

## 安装

```powershell
cd "你的交付包目录"
python -m pip install -r requirements.txt
python -m playwright install chromium
```

## 运行

```powershell
python start_browser.py
python fb_ads_flow.py
```

第一次先运行 `start_browser.py` 启动常驻 Chromium，并完成 Facebook 登录。以后保持这个浏览器打开，需要执行任务时只运行 `fb_ads_flow.py`。任务完成后 Python 会自动断开并退出，但 Chromium、标签页和登录状态都继续保留。进入测试页面后，在 PowerShell 中按 Enter 才会开始。

`config.json` 是可安全分发的空白模板。首次运行会把真实数据写入已忽略的 `config.local.json`；目标数据集、转化事件、地区、广告正文和广告标题均在本地配置中维护，不要把 `config.local.json` 提交或打包。

## 失败诊断

脚本失败时会在 `diagnostics/日期-时间/` 自动生成标准诊断包。诊断包使用普通的
JSON、JSONL、Markdown、文本和 PNG 文件，不依赖 Codex，可以交给其他 AI 或开发者分析。

优先把整个诊断目录压缩后提供给 AI，并要求它先判断根因，再修改脚本，只执行失败步骤及
前后相邻步骤的最小回归测试。诊断包不会记录 Cookie、请求头、响应正文、密码或完整 DOM，
URL 查询参数和长数字标识会被脱敏；截图仍可能包含广告账户和业务信息，分享前必须人工检查。

`popup_guard_enabled` 默认开启。弹窗守卫只自动处理明确无风险的提示按钮，例如“以后再说、暂不、知道了、跳过”；支付、预算、发布、政策、验证、权限和删除类弹窗不会自动确认。
