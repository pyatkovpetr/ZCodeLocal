# 外部会话导入向导

2026-11-25。桌面设置里的「会话导入向导」只读扫描本机 Claude Code、Codex、Kimi、Cursor 的历史，标出有用和没用的会话，再把用户勾选的会话导入当前 ZCode 任务列表。

筛选不调用模型。规则取自 Orion 知识库导入（`history_labels.noise` 与 `history_outcomes.evaluate` 里不依赖标注的结构条件）：

- 可见正文先去掉外壳标签：环境、时间、图片清单、IDE 选区、系统提醒，以及成对的 `<user_query>` / `<send_user_message_question_reply>`。后两种只留下里面的话；问题回复里的 JSON 只取 `question` 和 `answer`，不留 `questionItemId`。Codex 的 Guardian 决定（`risk_level` / `outcome`）不是消息。索引里的名字 `Guardian review` 不是标题，改用去掉外壳后的第一句用户话。单独一行的开标签或闭标签不进历史。
- 正文按记录往下读，不因某一行工具输出很大就停在第一段环境信息上。单行超过上限就跳过这一行并继续。可见历史只保留用户和助手的对话，环境块本身不进会话。
- 没有足够长的用户任务，视为没用。
- 没有足够长的助手答复，也没有成功的工具结果，视为没用。
- 记录到中断或失败，且没有上述结果，视为没用。

有用户任务，并且有助手答复或成功的工具结果，视为有用。未知工作区只是备注，不单独把会话打成没用。

桌面首次引导把这一步放在第一位，标题是「Импорт сессий」。后面的 Claude 工作区选择、技能、MCP 和命令仍按原顺序保留。

扫描不写会话。导入按来源、目录与来源会话 ID 生成稳定任务 ID，保存历史快照。来源目录存在时按真实路径复用唯一活动项目，没有则创建；来源目录缺失时回退当前工作区并复用已有项目，不为临时工作区创建项目。索引写入和项目归属在同一个事务内完成。根目录有歧义、项目已失效或无法保存时报告该条失败，不将未归类任务计为成功。重试可以补齐空归属，但不能覆盖已移到其他项目的任务。两边目录都不存在时跳过。不清理其他创建操作的预留行。

来源勾选立刻过滤当前列表，不重新扫描。列标题是「已勾选 / 该列可见条数」。取消一条或关掉一个来源，这两个数一起变。引导里没有单独的导入按钮：「继续」按当前勾选在后台开始导入，并立刻进入下一步。设置页里的同一张卡片仍保留导入按钮。同一次引导里再次点「继续」不会再导一遍。

来源目录与 Orion 相同，并加上各应用自己的个人文件夹：

- Claude：`CLAUDE_CONFIG_DIR` 或 `~/.claude/projects` 下的 `.jsonl`。
- Codex：`CODEX_HOME` 或 `~/.codex` 的 `sessions` 与 `archived_sessions`（`.jsonl` 和 `.jsonl.zst`）。不打开 `state_*.sqlite`。
- Kimi：`~/.kimi/sessions` 与 `~/.kimi-code/sessions` 的 `context.jsonl` / `wire.jsonl`。
- Cursor：`~/.cursor/projects` 里的 `agent-transcripts/**/*.jsonl`，另外仍读 `%APPDATA%/Cursor/User` 的 `state.vscdb`。同一 id 优先留有正文的那份。

只读打开，不修改来源文件。向导先做快速清点：只看文件名和 Codex 的 `session_index.jsonl`，几秒内显示数量并允许继续。正文分类在后台替换列表，不挡住窗口。扫描每处理一条会话就把 Host 事件循环让出去，避免挡住 Agent 的第一帧 SQLite 状态。
