# 业务工作流与固定运行时接口

此文件是业务工作流包唯一可依赖的运行时接口。业务代码不得自行猜测诊断器参数，也不得重建运行时。

## 传入对象

运行时向 `run_workflow(page, config, control, diagnostics)` 传入：

- `page`：已连接的 Playwright async `Page`。
- `config`：仅业务输入。
- `control`：`await checkpoint(step_id, message, risk=...)`；`await safe_stop(reason)`。
- `diagnostics`：见下方固定签名。

## 诊断固定签名

```python
diagnostics.step(step_id: str, goal: str, *, safe_to_retry: bool = True) -> None

await diagnostics.evidence(
    page,
    phase: str,
    *,
    locator=None,
    locator_description: str = "",
    authoritative_state: dict | None = None,
    expected_state: dict | None = None,
    result: str = "observed",
)
```

业务代码只传入原始 locator 和结构化状态；运行时负责命中数、截图、页面状态、脱敏和诊断包写入。

## 强制业务守卫

1. **创建边界**：流程若要求“新建草稿”，只能从创建入口开始。检测到既有草稿或非入口的可编辑阶段，必须 `safe_stop`，不得继续修改。
2. **集合状态**：地点、语言、素材、受众等多选值，必须读取已选集合并比较目标集合；不得只因页面出现某段文字就判定完成。
3. **冲突默认值**：目标集合与默认值冲突时，若已获用户确认，必须显式移除冲突项并验证；未获确认时，流程只能停在确认前，不能交付为最终可执行工作流。
4. **证据点**：高波动组件至少记录 `before`、`after` 与 `failed/terminal` 证据。

## 回归夹具最低要求

每个高风险组件至少包含：未设置、已满足、默认值冲突、候选层展开、一个页面变体。夹具验证业务状态机，而非重测运行时本身。
