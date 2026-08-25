# Google Ads 自动化交付包

此目录使用电脑安装的**正式版 Google Chrome**，不会启动 Playwright Chromium。

## 两个入口

- `打开 Google Ads 专用浏览器.cmd`：启动带远程调试端口的专用 Chrome。可用于日常登录、人工处理验证码和准备页面；之后无需关闭，即可运行自动化脚本接管。
- `Google广告一键启动.cmd`：启动或接管专用 Chrome，并执行 Google Ads 自动化。

首次运行会创建独立资料库（默认位于 `%LOCALAPPDATA%\GoogleAdsAutomation\browser-profile`）并提示登录原有 Google 账号。它不是新 Google 账号；资料库、端口和日常 Chrome 相互隔离。

此目录是一个可选 Google Ads 工作流包；它不会创建桌面快捷方式，也不会自动绑定通用浏览器实例。实例与工作流的关联应由后续的工作流配置明确指定。

## 安全与并发

- 同一个资料库不能同时由两个 Chrome 实例使用。
- 并行运行多个广告账号时，必须为每个实例配置不同的 `profile_dir` 和 `cdp_url` 端口。
- CDP 仅绑定 `127.0.0.1`，不会开放给局域网。
- 第一次运行保留 `dry_run: true`，只检查页面入口，不创建草稿。
- 登录、验证码、发布、预算、付款、删除和验证均需人工处理或确认。
- 本次录制的成功边界是进入“关键字和广告”阶段；脚本不会填写关键字或广告，也不会确认预算或发布。
- 录制文件虽声明为 v4，但没有提供 `stateContract`，且 `flowName`、`stageNote` 为空；脚本因此使用动作前后组件状态推断，并在无法取得权威状态时安全停止。

## 录制到实现的映射

| JSON order | 业务函数 | 诊断步骤 ID | 处理方式 |
| --- | --- | --- | --- |
| 1–10 | `choose_goal` | `recording:1-12` | 创建新的潜在客户搜索广告系列；移除“联系人”目标需配置预授权 |
| 11–17 | `configure_campaign_identity` | `recording:13-23` | 名称、网站、出价全部来自配置；已满足则跳过 |
| 18–27 | `configure_location_and_language` | `recording:24-34` | 用已加入地点行和已选语言 chip 做权威校验 |
| 28–31 | `pass_ai_max` | `recording:35-36` | 保持 AI Max 当前值，进入“关键字和广告”即停止 |

滚动步骤 8、10、14、20、22、23、29、31 仅作导航证据，不复现固定距离。录制中的候选层点击被合并为组件状态机操作。

## 客户配置

`google_ads_config.json` 是本地配置，不应上传或交付给其他客户。可选字段：

```json
{
  "profile_dir": "D:\\AdsProfiles\\customer-a",
  "chrome_executable": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "cdp_url": "http://127.0.0.1:9223"
}
```

未填写 `profile_dir` 时，使用当前 Windows 用户的 LocalAppData 目录；未填写 `chrome_executable` 时，启动器自动查找 Chrome 的常见安装位置。
