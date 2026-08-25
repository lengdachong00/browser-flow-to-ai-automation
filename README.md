# FB Ads Automation

> 当前协议版本：Chrome 采集插件 v0.41.5 / JSON v4 / portable-browser-diagnostic v2。

生成提示词提供两个版本：`AI_AUTOMATION_PROMPT_CORE.md`用于日常生成和A/B测试；`AI_AUTOMATION_PROMPT.md`保留为完整参考版。默认优先使用精简核心版，具体机械规则交给候选包校验器。

跨平台链路以 [STATE_CONTRACT_PROTOCOL.md](STATE_CONTRACT_PROTOCOL.md) 为准：录制事件必须归并为带目标状态和权威证据的业务状态契约，再映射到组件状态机、诊断证据和离线回归测试。

AI 生成候选包后，可先执行 `python validate_candidate_package.py <候选包目录>`，拦截常见的错误正则、模糊关键定位、缺少作用域、缺少副作用检查点和“找不到即成功”。

## 同条件双录制（第一阶段）

为了先解决“相同初始状态仍无法稳定生成”的问题，可以对同一流程录制两次。两次必须保持同一账号、入口、初始状态、输入数据、业务目标和操作顺序。双击 `合并两次相同条件录制.cmd`，依次选择两份 v4 JSON 和输出位置，即可生成 `cross-recording-workflow-evidence`。

合并器会按业务意图、动作、控件角色和去除图标噪声后的名称进行顺序对齐，并输出：

- 两次都现场接受的稳定定位器；
- accessible name 的不稳定装饰文字；
- 两次都出现或仅单次出现的控件变化；
- 不能安全对齐的步骤；
- 是否具备进入候选生成的基础事实。

该阶段只提高页面事实置信度，不推断追加/严格替换、默认值处理、保存或发布等业务规则。存在未匹配步骤或没有双录制稳定定位器时，结果会保留为待审查项，不会静默丢弃。

如果系统要求定向补录，可在命令行追加 `--supplement <补录JSON>`。补录只用于支持完整录制中未匹配的局部步骤，不会因为缺少完整流程前后段而被当作异常。

用于内部交付的 Chrome 业务流程录制插件与 FB 广告自动化一键运行包。

## 目录

- `chrome-extension/`：Chrome 插件源码，可在 Chrome 的“加载已解压的扩展程序”中使用。
- `colleague-delivery-package/`：给同事的一键运行包源码及安全配置模板。
- `release-artifacts/`：可直接分发的 ZIP 成品。

## 使用方式

Chrome 插件的安装与操作方式见 `chrome-extension/README.md`。

同事交付包的环境准备、首次配置和运行方式见 `colleague-delivery-package/README.md`，Windows 用户也可打开 `使用说明.html`。首次运行前应在本机填写 `config.json` 中留空的任务网址和素材目录。

将两份同条件录制 JSON 交给 AI 生成脚本时，日常优先使用根目录的 `AI_AUTOMATION_PROMPT_CORE.md`；`AI_AUTOMATION_PROMPT.md` 作为完整参考。生成包应通过本仓库的构建器与校验器处理，无需把本地校验器源码上传给 AI。

## 安全边界

仓库只保留空白、安全的同事配置模板。禁止提交以下内容：

- `browser-profile/`、Cookie、登录状态或其他浏览器用户数据；
- 账号专属配置、密码、令牌、验证码或恢复码；
- 运行日志、失败截图、业务截图和测试素材；
- Python 缓存及其他本机生成文件。

根目录 `.gitignore` 已覆盖上述常见路径，但提交前仍应人工检查变更清单。真实配置建议写入被忽略的 `config.local.json`，或仅保存在本机安全位置。

## 成品版本

- Chrome 插件：`chrome-business-flow-collector-v0.31.0.zip`（最新版）
- Chrome 插件：`chrome-business-flow-collector-v0.30.0.zip`（历史版）
- 同事交付包：`FB广告自动化-同事交付包.zip`
# 自动定位证据核对

正式校验会通过 `locator_evidence_analyzer.py` 直接解析候选包中的 Playwright 定位器及作用域链，并与双录制合并证据比较。候选包不需要自行声明使用了哪个 `evidenceId`；稳定证据编号用于本地框架定位差异。当前支持常见的 `get_by_role`、`get_by_text`、`locator`、`filter`、变量作用域链以及简单角色定位包装函数。
