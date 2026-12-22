# 6. 记忆

Agent 把长期记忆放在两个 Markdown 文件里。你和 agent 编辑的是同一批文件：它用文件工具，你用任何编辑器。它们跨会话保留，`/new` 和 `/clear` 之后也在。这一章讲怎么查看、修改和清除它们。

::: warning 0.6.0 的变化
0.5.x 及以前，记忆存在 SQLite 里，由 `save_memory` 工具写入。当时保存的记忆还在 `memory.db` 里，需要你[导入](#导入-0-5-x-的记忆)。`/memory` 的 `list`、`search`、`tag`、`user`、`project`、`delete`、`status`、`crystallize` 和 `review` 都已移除：直接打开文件即可。
:::

## 记忆存在哪里

都在 `~/.agentao/memory/` 下：

| 文件 | 内容 |
|------|------|
| `user.md` | 在所有项目里都成立的事实 |
| `projects/<name>-<hash12>.md` | 关于本项目的事实，在项目内任何目录启动的会话共用 |
| `projects/<name>-<hash12>.sessions.jsonl` | 每次上下文压缩成功后的一条摘要，让被压缩过的会话仍能影响以后的会话 |

`<name>-<hash12>` 来自项目根目录的路径，所以项目改名、移动或新建 worktree 之后，文件是空的。想沿用旧内容，就把旧文件改成新名字。

会话历史不是记忆，它按会话保存在 `.agentao/sessions/`。

## Agent 怎么使用记忆

系统提示词把两个路径告诉 agent。没有专门的记忆工具。

- **「记住……」**：它用 `write_file` 追加一条，写进 `user.md` 或项目文件。
- **「改成……」或「忘掉……」**：它用 `replace` 修改或删除那一行。
- **「你记得什么？」**：它读文件。

在 `workspace-write` 下这些写入不需要确认；在 `read-only` 和 `plan` 模式下会被拒绝。你在 `permissions.json` 里的 `deny` 规则仍然优先。子 agent 不能写工作区之外的记忆，值得保留的事实由它报告给主 agent。

## 记忆怎么进入 prompt

只有一个块：系统提示词末尾的 `<memory-stable>`。

- **每个文件的内容**，最多 4 KB。更长的文件在最后一个完整行处截断，并请 agent 整理。修改在下一轮生效；agent 自己改的，在那次工具调用之后就生效。
- **本项目以往会话的摘要**，至多 3 条，合计不超过 800 字符。本次会话自己的摘要不会重复放进去：它们已经以 `[Conversation Summary]` 块的形式在会话历史里。

看起来像凭据的字符串在提示词里会被脱敏，文件本身保持原样。

要让 `agentao run` 不使用记忆，传 [`--no-memory`](./12-non-interactive#长期记忆-memory、-no-memory)。

## `/memory`：查看文件

```text
> /memory

Memory files

/home/me/.agentao/memory/projects/shop-3f2a9c81d4e7.md (52 bytes)
- Tests run with `uv run pytest`
- Deploys go out on Tuesdays

/home/me/.agentao/memory/user.md (not created yet)

Edit the files directly, or ask the agent to. Use /memory import for 0.5.x long-term facts. Old session summaries stay in SQLite.
```

它打印每个文件的路径、大小和内容；如果只有开头部分会到达模型，也会说明。

## 导入 0.5.x 的记忆

Agentao 0.6.0 不会自动读取旧数据库。请在终端或会话里执行一次导入：

| 终端 | 会话里 | 导入什么 |
|------|--------|----------|
| `agentao memory import` | `/memory import` | `~/.agentao/memory.db` 导入 `user.md` |
| `agentao memory import --project` | `/memory import project` | 除上面之外，再把当前目录的 `.agentao/memory.db` 导入项目文件 |

- **绝不改动已存在的文件。** 如果 agent 已经写过 `user.md`，导入会跳过它，并说明库里还有多少条记忆。请把该文件改名，再导入一次，然后合并两个文件。被 `/memory clear` 清空的文件也算已存在，请先删掉它。
- **写上 `project` 就表示你同意。** `.agentao/memory.db` 可能是随仓库来的，导入后其中的内容会进入本项目之后的每个会话。只在信任它时才导入，导入后请看一遍文件。
- **一次处理一个目录。** 0.5.x 把项目数据库放在启动它的目录里。如果你是在子目录里启动的，就到那个子目录执行命令。它们都写进同一个项目文件，所以只有第一次导入会写入。
- **不导入**会话摘要和等待审阅的条目。数据库以只读方式打开，内容保持原样。
- 每条记忆写成一个列表项，旧的 key 放在括号里。看起来像凭据的字符串会被脱敏。
- 最旧的记忆排在最前。文件超过 4 KB 时，最新的那些不会到达模型，直到你缩短文件或让 agent 合并它。导入时会提示。
- 终端命令不需要 API key，也不需要 `[cli]` extra。数据库读不了或文件写不了时退出码为 `1`；跳过文件不算错误。

## `/memory session`：本次会话的摘要

显示本次会话的压缩摘要，至多最新 10 条、最后 2,000 字符。用来确认 agent 对已经看不到的那些轮次还知道什么。

## `/memory clear`、`/clear` 和 `/new`

| 命令 | 会话历史 | 会话摘要 | 长期记忆文件 |
|------|----------|----------|--------------|
| `/new`、`/clear` | 清除 | 保留 | 保留 |
| `/memory clear` | 保留 | 清除 | 确认后清除 |

- 「会话摘要」指本项目**所有**会话的摘要。其他项目的摘要不受影响。
- `/memory clear` 也会清空所有项目共用的 `user.md`。它在询问之前先列出要清除的内容。
- 执行 `/new` 或 `/clear` 后，以前会话的摘要仍会进入 prompt：至多 3 条，合计 800 字符。刚离开的会话如果压缩过，它的摘要也在其中。
- 只想删除摘要时，删掉 `~/.agentao/memory/projects/` 里本项目的 `.sessions.jsonl`，再开一个新会话。`/memory` 会显示本项目 `.md` 文件的名字，摘要文件与它同名，后缀是 `.sessions.jsonl`。
- 没有备份，也不能撤销。只想忘掉一条事实，就编辑文件，或让 agent 去改。
- 有内容没能清除时，命令会指出是哪一项，不会报告成功；原因在 `agentao.log` 里。符号链接形式的记忆文件不会被写穿，所以会这样报告。

## 备份与迁移记忆

文件是纯文本，直接复制：

```bash
cp -R ~/.agentao/memory ~/agentao-memory-backup
```

换一台机器或换一个路径后，项目文件要改用那里的项目根目录对应的文件名。在项目里运行 `/memory` 就能看到。

## 容易踩的坑

- **Agent 存了你不想要的东西。** 删掉那一行，或让 agent 删。如果总是这样，就告诉它（「不要保存关于 X 的记忆」）。
- **记忆 ≠ skill。** skill 教 agent 怎么做一件事；记忆告诉它关于你或项目的事实。
- **记忆 ≠ 项目规则。** 项目里所有人都要遵守的规则写进 `AGENTAO.md`，提交到 git。
- **密钥。** 提示词要求 agent 不要存储凭据，但不会阻止写入。不要让它记密码或 token。
- **长文档。** 放在文件里，记忆里只存路径。
- **两个会话同时编辑。** 两个会话在同一时刻修改同一个文件，可能丢掉其中一次修改。

## 故障排查

### 记忆没进 prompt

1. 运行 `/memory`，确认文件里有这段文字，而且没有落在 4 KB 截断之后。
2. 如果显示 `symbolic link, not read`，把链接换成真实文件。
3. 如果显示 `unreadable`，原因在 `agentao.log` 里。检查文件权限。
4. 写在别的项目文件里的事实不会显示在这里。处处成立的事实请移到 `user.md`。
5. `agentao doctor` 不启动会话就能列出这些文件、大小和目录权限。

### 会话摘要不见了

- 只有一次完整压缩**成功**时才会写摘要。短会话根本不压缩，自然没有摘要。
- 在 token 上限处被截断的摘要不会被采用：这次压缩以 `summary_truncated` 失败，历史保持原样。它和空摘要一样计入熔断器。例外是 API 报上下文溢出后的那次压缩：如果响应里已有摘要正文，就保留它，注明不完整，并在 `agentao.log` 记一条 warning，因为最后一步根本不保留摘要。这样的摘要只供当前会话使用，不会保存给以后的会话。
- 自动压缩连续失败三次后，熔断器会暂停自动压缩。这时 `/context` 显示 `Compact breaker: open (3/3 consecutive failures, last: …)`。跑一次 `/compact`：它以探针身份运行，成功即复位熔断器。`/clear` 同样会复位。
- 压缩也可能被有意**取消**：`PreCompact` 命令钩子返回 `{"hookSpecificOutput": {"compactionDecision": "cancel"}}`，或宿主的 `compaction_controller=` 返回取消。取消不计入熔断器，`/context` 里也看不到，去 `agentao.log` 里找 `Compaction cancelled:`。
- `/memory clear` 会删掉**所有**会话的摘要。`/new` 和 `/clear` 不删。

## 接下来读什么

| 想做的事 | 读 |
|---|---|
| 排查 context 爆炸 | [7. 上下文与状态](./7-context-status) |
| 在嵌入宿主里使用、隔离或清除记忆 | [Part 5.5 · 记忆系统](/zh/part-5/5-memory) |
| 了解记忆在系统提示词里的位置 | [Part 5.6 · 系统提示定制](/zh/part-5/6-system-prompt) |

---

::: info 这一章在体系里的位置
`/memory` 读取 `agent.memory_files`，`/memory import` 调用 `agentao.memory.migration`，`/memory clear` 调用 `Agentao.clear_memory()`。嵌入宿主用的是同一套接口。
:::

::: tip 真相源头
命令语法：`/help`。行为：[`agentao/cli/commands_ext/memory.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands_ext/memory.py)。记忆文件：[`agentao/memory/files.py`](https://github.com/jin-bo/agentao/blob/main/agentao/memory/files.py)。
:::
