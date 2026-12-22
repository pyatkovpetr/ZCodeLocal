# 连续安全只读结果投影去重（Repeated Safe Read Projection）

> 状态：设计已定，随实现补回归证据。
> 范围：只改主 agent loop 模型请求的消息投影；历史、落盘、工具执行与 schema 不变。

## 1. 目标

模型连续多次调用同一个安全只读工具（`Read` / `Glob` / `Grep`）、入参与结果都完全相同时，请求里只保留
**最后一对** `assistant(tool call) + tool result`，其余重复对不发给 provider。防止 agent 在已拿到结果后
继续重复同一读取，造成 tool loop 与上下文膨胀。

Provider-neutral：过滤发生在 OpenAI Chat / Responses / Anthropic 之前的统一请求装配里，所以对所有走
主循环的模型生效；成对删除，不会给任何 provider 留下悬空 `tool_call_id` / `tool_use_id`。

## 2. 非目标（不变量）

- **不改 canonical history**：`messageHistory`、`turnRequestState.entries`、持久化、resume / 冷恢复、
  compact 选取区间一律不感知本过滤；同一会话重放仍得到同一条历史。
- 不改工具 schema、描述、权限、执行、事件与 UI/V4 投影；tools 段字节不变。
- 不改 `Read` 自带的 `file_unchanged` 去重（`docs/design/v2/tool/01-read.md`「重复读取 dedup」）。
- 不在 compact 摘要、compact 估算、Memory Agent、目标校验等辅助请求上启用。

## 3. 作用点与开关

唯一启用点是主 agent loop 的请求准备（`turn-loop.ts` 调 `prepareRuntimeProviderRequest`，新参数
`antiLoopSafeReads: true`）。`prepareRuntimeProviderRequest` 内按注册表判定安全工具名后，把
`safeReadOnlyToolNames` 传给 `buildProviderRequestMessages`；该参数未传时投影原样返回。
预演（context-composition preview）走同一入口，因此组成统计与真实请求一致。

## 4. 成对候选

一对候选必须同时满足：

| 条件 | 理由 |
| --- | --- |
| `assistant` 条目无可见正文（`""` 或空数组）且恰好 1 个 `toolCalls` | 只折叠纯调用轮，不碰带推理/正文的回复 |
| 调用 `modelCallWrapper` 为空 | 排除 provider 内置工具轮次 |
| 调用名同时属于固定名单 `{Read, Glob, Grep}` **且** `registry.get(name)` 就是内置的 `readToolEntry` / `globToolEntry` / `grepToolEntry` | 排除 MCP（`mcp__*`）、插件、同名伪装工具；标识比对，而非仅看名字 |
| 紧随其后的 `tool` 条目 `toolCallId`/`toolName` 与该调用一致、`isError !== true`、无 `modelCallWrapper` | 只折叠成功结果；错误、中断、服务端结果不动 |
| 结果正文非空白，且不等于 `READ_FILE_UNCHANGED_STUB` | 不删唯一正文副本；`file_unchanged` 占位本身引用「更早的 tool_result」，不能成为被保留的孤本 |

## 5. 连续重复与保留规则

- 重复签名 = `name + stableJson(input) + stableJson(resultContent)`（键排序，数组保序）。
- 只有**紧邻**的成对轮（`[A1,R1][A2,R2]…`，中间不夹任何其它条目）才构成一段重复；用户输入、提醒/附件、
  其它工具调用都会切断该段。不跨 user turn 合并。
- 每段长度 ≥ 2 时保留**最后一对**，删除段内更早的对；长度 1 原样保留。
- 删除以「对」为单位：同一对的 assistant 调用与 tool result 同时删除；若删除后 assistant 变成空轮，
  连同 assistant 条目一起删（本规则下天然成立，因为该 assistant 只含这一个调用）。

## 6. 来源归属与请求收尾

过滤发生在 provider 投影渲染之前（`deriveGenUiStates` 之后、`renderProjectedEntryToModelMessage` 之前）。
被删条目的 `sourceEntries` / `originEntries` 随之不出现；`latestRealUserMessageIndex` 在过滤后的数组上
重算（用户条目从不被删，语义不变）；cache-control 仍在过滤后统一打点。context 组成统计按实际发送的消息
计算，因此重复副本不再计入。

## 7. 已知限制

- `Read` 返回 `file_unchanged` 的连续占位不折叠：每个占位都引用更早结果，折叠可能留下失效引用。
- 非紧邻的重复（中间有提醒或其它工具）不合并；只消除真正的连续 loop。
- 一次 assistant 带多个调用（并行工具）不参与折叠；逐轮重复仍是主场景。
- compact / 估算路径不去重，token 估算可能略高于实际请求（保守侧）。

## 8. 回归

- `apps/zcode-cli/packages/core/tests/repeated-safe-read-projection.test.ts`：候选判定、连续段折叠、
  历史不变、无悬空 tool id、`sourceEntries` 对齐。
- 既有 provider 序列化测试（`empty-tool-name-projection.test.ts`）覆盖三种 wire 格式不受影响。
