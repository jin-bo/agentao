# 5.5 记忆系统

> **本节你会学到**
> - 记忆保存的两类数据：长期记忆的 Markdown 文件和会话摘要
> - 每一类何时开启、存在哪里、怎么隔离租户
> - 在宿主里怎么展示和清除记忆

记忆让 agent **跨会话记住东西**：用户偏好、项目事实、约定。它和会话历史不同，会话历史只保存本次会话的消息。

| 类别 | 存储 | 谁写入 |
|------|------|--------|
| **长期记忆** | 两个 Markdown 文件：`user.md` 和 `projects/<name>-<hash12>.md` | 模型，用 `write_file` 和 `replace`；用户，用任何编辑器 |
| **会话摘要** | 项目的 `.sessions.jsonl`，或内存 | 上下文压缩器 |

两者都经同一个块到达模型：系统消息末尾的 `<memory-stable>`。

::: warning 0.6.0 的变化
0.5.x 及以前，记忆存在 SQLite 里。`save_memory` 工具、`<memory-context>` 召回、记忆晶化器、它的审阅队列和 `MemoryGuard` 都已移除。Agentao 不再打开任何 `memory.db`：文件还在磁盘上，但在你[导入](#导入-0-5-x-的记忆)之前，里面的内容都不会到达模型。见[为 0.5.x 编写的宿主](#为-0-5-x-编写的宿主)。
:::

## Markdown 记忆文件

长期记忆就是两个 Markdown 文件，模型用普通的文件工具编辑它们。没有专门的记忆工具：`save_memory` 已在 0.6.0 移除（设计 [`file-based-memory.md`](https://github.com/jin-bo/agentao/blob/main/docs/design/file-based-memory.md) §4.1–§4.3）。

```
<memory root>/                 # 默认 ~/.agentao/memory/
  user.md                      # 在所有项目里都成立的事实
  projects/
    <name>-<hash12>.md         # 关于本项目的事实
    <name>-<hash12>.sessions.jsonl
```

**何时开启**（仅限关键字参数 `memory_dir=`）：

| 构造方式 | 长期记忆文件 |
|----------|--------------|
| 裸 `Agentao(...)` | 关闭 |
| `build_from_environment()` | 开启，位于 `~/.agentao/memory/` |
| `build_from_environment(memory_manager=...)` | 关闭。宿主的 manager 可能正是它隔离用户或租户的手段，因此运行账户的 `user.md` 不进入这些会话 |
| `build_from_environment(filesystem=...)`，且不是 `None`、也不恰好是 `LocalFileSystem` | 关闭，理由相同。`LocalFileSystem` 的子类算宿主文件系统 |
| 两者之一，显式传入 `memory_dir=` | 使用该根目录；`None` 表示关闭 |

相对路径的 `memory_dir` 相对于 `working_directory`。不要把它放进工作目录的 `.agentao/` 里：工厂会把那里的未知条目当作项目配置，下次启动可能解析出另一个项目根目录，从而打开新的空项目文件。未传 `memory_manager=` 时，该根目录也存放项目的会话摘要，规则见[会话摘要](#会话摘要)。

**模型看到什么。** 系统消息末尾有一节 *Long-term Memory*，列出两个绝对路径及用法。用法说明只提 agent 实际拥有的工具：用 `write_file(..., append=true)` 追加一条，用 `replace` 修改或删除一行，用 `read_file` 读回文件。文件内容以 `<memory-file>` 元素放进 `<memory-stable>`。每个文件最多显示 4,096 字节，在最后一个完整行处截断，并附一行提示，请模型整理该文件。每个文件先经过脱敏（`secret_scan.redact`）、去除 Unicode 标签字符和 XML 转义。符号链接形式的记忆文件只显示一行说明，不读取。每批工具调用之后会重新读取这两个文件，只有渲染结果变化时才重建系统消息。

**写到工作区之外。** 记忆文件通常在工作区之外，`write_file` 和 `replace` 在那里拒绝写入。父 agent 自己的这两个工具有一个例外：绝对路径的 `file_path` 规范化后与某个记忆文件的路径完全相同。`~/…`、相对路径或别名写法都不算记忆写入；符号链接形式的记忆文件被拒绝。子 agent 没有这个例外。位于工作区内的记忆文件就是普通的工作区文件。

**权限。** 没有规则时，在 `workspace-write` 下写 `~/.agentao/` 下的文件会询问。因此 agentao 为每个文件和工具各加一条 `allow` 规则（来源 `injected:memory`），只加到**它自己构建的**引擎里：工厂的、`permission_mode=` 预设的，以及 ACP 服务器的。你传入的 `permission_engine=` 永远不会被修改，所以那里记忆写入会询问。你自己的 `deny` 规则仍然优先。

**目录。** 使用默认的本地文件系统时，根目录和 `projects/` 若不存在，启动时以 `0700` 权限创建，不创建任何文件。如果你在自己的 `filesystem=` 下用 `memory_dir=` 开启记忆，文件通过它读取，不创建目录：布局由你负责，并且必须允许这些路径。

提示词要求模型不要存储凭据，但不会阻止写入。脱敏发生在内容离开文件、进入提示词的地方。跨会话摘要尾部也同样先脱敏，再截取最后 800 个字符。

## 会话摘要

只有一次完整压缩**成功**时，上下文压缩器才写一条摘要（`ContextManager.commit_compaction`）。被跳过、被取消或失败的压缩什么都不写，microcompaction 也不写摘要。压缩窗口里含 MCP skill 内容时，这条摘要同样不保存。

一条摘要只走一条通道到达模型：

| 摘要来自 | 通道 |
|----------|------|
| 当前会话 | `agent.messages` 里的 `[Conversation Summary]` 块 |
| 以往会话 | `<memory-stable>` 里的 `<session>` 部分 |

`get_cross_session_tail()` 先取最新 10 条摘要，去掉 `session_id` 是当前会话的，再把剩下的至多 3 条连起来，只保留其中最新的 800 字符（`SESSION_TAIL_CHARS`）。尾部每个会话只在第一次构建 prompt 时读一次，之后只有 `archive_session()` 或清除后才重读。轮次和压缩都不读摘要文件。

摘要存在哪里（按顺序，先匹配的生效）：

| 情况 | 存储 |
|------|------|
| 宿主传了 `memory_manager=` | 那个管理器的 `project_store`，或构造它时给的 `summary_store=` |
| 没有记忆根目录（直接 `Agentao(...)` 且没传 `memory_dir=`，或 `memory_dir=None`），或根目录没有项目键 | 内存：同一个 agent 的多个会话之间保留，agent 关闭就没了 |
| `filesystem` 是默认的 `None` 或恰好是 `LocalFileSystem` | `<记忆根目录>/projects/<name>-<hash12>.sessions.jsonl`；工厂的根目录是 `~/.agentao/memory/` |
| 传了别的 `filesystem=` | 内存 |

在项目根目录和它的子目录里启动的会话共用这个项目文件。文件每行一个 JSON 对象，每次压缩成功后追加一行；因 token 上限被截断的摘要不写入；读不了的行会被跳过。摘要文件本身是符号链接时既不读也不写。清除就是删掉这个文件。0.5.x 写进 `.agentao/memory.db` 的摘要还留在那里，但不再被读取。

当前会话 id 由 `archive_session(session_id)` 设置。CLI 和 ACP 都传入对话自己的 id，所以恢复的对话不会把自己的摘要再经尾部注入一遍。**自己恢复对话的宿主也要这样做：**

```python
agent.memory_manager.archive_session(conversation_id)
```

不传参数时，`archive_session()` 会生成一个新的随机 id。被恢复对话自己的摘要就会被当成"以往会话"送回来，模型会看到两遍。`archive_session()` 返回 `None`，不读任何存储。

## 存储读不了时

记忆不会让会话停下来。读不了的记忆文件不进入提示词，`agentao.log` 里有一条警告。摘要保存失败时记一条警告，压缩照常生效。摘要存储读不了时，以往会话的摘要不进入提示词。

`MemoryManager.take_store_problems()` 对每个打不开或读不了的会话摘要存储返回一条消息，每条只返回一次。CLI 在提示符出现前和每轮 `/goal` 之后打印它们。嵌入 Agentao 的宿主可以在每轮之后调用：

```python
reply = agent.chat(message)
for problem in agent.memory_manager.take_store_problems():
    ui.warn(problem)
```

## 选择宿主要保存什么

| 你想要 | 传入 |
|--------|------|
| 没有长期记忆，摘要只在内存里 | 裸 `Agentao(...)`，或 `build_from_environment(memory_dir=None)` |
| 两者都存到你自己的目录 | `memory_dir=<dir>` |
| 摘要放进你自己的存储，不要 Markdown 文件 | `memory_manager=MemoryManager(project_store=<你的存储>)` |
| 后两者都要 | 同时传 `memory_manager=` 和 `memory_dir=` |

`build_from_environment()` 构造的 agent 共用 `~/.agentao/memory/user.md`；同一项目根目录下的不同工作目录共用项目文件，也共用对它们的清除。只区分 `working_directory` **不算**隔离。多租户隔离见 [6.4 多租户与文件系统](/zh/part-6/4-multi-tenant-fs#用户级记忆的陷阱)。

你传入的 manager 由你关闭：`agent.close()` 不会关它，之后请调用 `agent.memory_manager.close()`。

### 自己的摘要存储

`MemoryManager(project_store=...)` 可以把会话摘要存进任何实现了 `MemoryStore` 摘要方法的对象（`agentao/capabilities/memory.py`）：

```python
save_session_summary(record) -> None
list_session_summaries(session_id=None, limit=20) -> list   # 最新的在前
clear_session_summaries(session_id=None) -> int             # None 清除所有会话
```

`MemoryStore` 协议里的其他方法（长期记忆和审阅队列）已弃用。Agentao 不调用它们，0.7.0 会移除。`SQLiteMemoryStore` 也还保留这些方法，供直接使用该存储的宿主调用。

## 子 agent 的记忆边界

子 agent 不与父 agent 共享任何记忆（`agents/tools/_inherit.py::_child_memory_manager`）。它没有记忆文件，没有记忆说明，也没有写记忆文件的例外。它自己压缩产生的摘要写进内存存储，随它一起丢弃。它的背景信息来自 `parent_context`；值得保留的事实由它报告给父 agent。

## 在宿主里做记忆管理界面

```python
# 展示：两个路径及其状态
if agent.memory_files is not None:
    for path, state in agent.memory_files.describe():
        print(path, state)              # 例如 "312 bytes"、"not created yet"

# 本次会话的摘要
for record in agent.memory_manager.get_recent_session_summaries(limit=10):
    print(record.summary_text)

# 全部清除
result = agent.clear_memory()
if not result.ok:
    print("仍未清除：", ", ".join(result.not_cleared))
```

`Agentao.clear_memory()` 先清空每个已存在的 Markdown 文件，再删除 manager 存储里的会话摘要。每一步都读回确认；某一步失败时继续后面的步骤；它从不抛异常，也不动会话历史。返回值有：

| 字段 | 含义 |
|------|------|
| `ok` | `not_cleared` 为空。**检查这一个** |
| `files_cleared` | 已清空的文件路径。原本不存在的文件不出现在任何列表里 |
| `session_summaries_cleared` | 摘要是否确认已删除 |
| `not_cleared` | 未能确认清除的路径，或 `"session summaries"`。符号链接形式的记忆文件不会被写穿，因此列在这里 |

只删除摘要时，调用 `agent.memory_manager.clear_all_session_summaries()`。只有确认删除时它才返回 `True`。

**合规价值**：「让用户看到 AI 记住了什么」和「忘记我」按钮常常是 SaaS 的硬性要求。

::: warning 实现「忘记我」之前
`clear_memory()` 只覆盖一个 agent 当前使用的文件。它覆盖不到：

- **其他根目录的 `user.md` 和摘要。** 按工厂默认值，`user.md` 属于运行进程的账户，不属于你的某个租户。
- **0.5.x 的数据。** 旧的 `memory.db` 不会被改动，导入之后也一样，里面的行还在。请自行处理这些文件。
- **各种记录。** 已保存的会话、replay 文件和 `agentao.log` 各自保留说过的话。
- **另一个正在运行的会话。** 它已读入的摘要会保留到它切换会话为止。
:::

## 记忆、会话历史与 AGENTAO.md

| 内容 | 用什么 |
|------|--------|
| 「我们这一轮刚讨论的」 | 会话历史（`agent.messages`；由 `clear_history()` 清除） |
| 「用户一直用 Python 和 tab 缩进」 | 记忆（`user.md`） |
| 「本项目用 Ruff 做 lint，端口 8080」 | `AGENTAO.md`（项目级约束，提交到 git） |
| 「这一轮需要技术方案」 | Plan 模式（不跨会话） |

## 为 0.5.x 编写的宿主

| 0.5.x | 0.6.0 |
|-------|-------|
| `MemoryManager.wipe_all()` | `Agentao.clear_memory()`。旧名字会抛 `AttributeError`：清除之后 Markdown 文件还在，不能看起来像成功 |
| `mm.get_all_entries()`、`search()`、`upsert()`、`delete()`、`save_from_tool()` 及审阅队列方法 | 已从 manager 移除。请直接读写 Markdown 文件。你自己的键值数据请用自己的存储，或在 0.7.0 之前直接使用 `SQLiteMemoryStore` |
| `MemoryManager(..., guard=...)`、`MemoryGuard`、`SensitiveMemoryError` | 已移除。改为在提示词里对凭据脱敏 |
| `MemoryManager(user_store=...)` | 仍接受，也会关闭它，但不再读写 |
| `clear_all_session_summaries()` 返回数量 | 返回 `True` 或 `False`，从不抛异常 |
| `agent.memory_tool`、`agent.memory_retriever` | 已移除 |
| `disable_tools={"save_memory"}`，或 `enabled_tools=` 里含 `save_memory` | 请删掉这个名字：它不再是内置工具，`Agentao(...)` 会抛 `ValueError`。要关闭长期记忆，传 `memory_dir=None` |
| `EventType.MEMORY_WRITE`、`MEMORY_DELETE` | 不再发出。名字保留，旧的 replay 文件仍能加载 |
| `ContextManager(llm, memory_tool, ...)` | `ContextManager(llm, max_tokens=..., memory_manager=...)` |
| `[i18n]` extra | 现在为空。它原来只为召回安装中文分词库 |

### 导入 0.5.x 的记忆

用户使用默认记忆目录时，可以自己执行 `agentao memory import`（[CLI 6 · 记忆](/zh/cli/6-memory#导入-0-5-x-的记忆)）。你传了自己的 `memory_dir=` 时，对每个库调用一次同一个函数：

```python
from agentao.memory.migration import import_legacy

result = import_legacy(
    old_workspace / ".agentao" / "memory.db",
    "project",                          # 取哪些行："user" 或 "project"
    agent.memory_files.project_path,    # 或 .user_path
)
if result.status == "failed":           # 其他值："imported"、"skipped"、"empty"
    print(result.error)
```

- 0.5.x 裸构造的 `Agentao(...)` 没有用户库，所以每条记忆的 scope 都是 `"project"`。
- 它直接使用本地磁盘，不经过 agent 的 `filesystem=`。调用它就是你的授权。
- 它只新建目标文件，绝不改动已存在的文件（`"skipped"`）。数据库以只读方式打开；失败时返回结果，不抛异常。
- 不导入会话摘要。

## ⚠️ 常见陷阱

::: warning 上线前务必处理
- ❌ **把大文档塞进记忆**：每个文件只显示前 4,096 字节
- ❌ **多租户共用记忆**：默认的 `user.md` 属于运行进程的账户
- ❌ **忘了记忆比 `clear_history()` 活得久**：「新会话」仍然记得

下面逐条给出完整做法。
:::

### ❌ 把大文档塞进记忆

记忆文件用来放简短的陈述。长文档放在仓库里，让 agent 需要时用 `read_file` 读。

### ❌ 多租户共用记忆

两个租户的 agent 如果都用 `build_from_environment()` 的默认值构造，读到的是**同一个** `user.md`。请为每个租户注入一个 `memory_manager=`；这样也会关闭 Markdown 文件，除非你再传一个按租户区分的 `memory_dir=`。

### ❌ 忘了记忆比 `clear_history()` 活得久

用户点「新会话」→ `agent.clear_history()`：清掉的是会话，不是记忆。如果「新会话」应当忘掉一切，还要调用 `agent.clear_memory()`，**并检查 `result.ok`**。

## TL;DR

- 长期记忆是两个 Markdown 文件，模型用 `write_file` 和 `replace` 编辑。会话摘要写进项目的 JSONL 文件。
- `build_from_environment()` 在 `~/.agentao/memory/` 下开启两者。裸 `Agentao(...)` 没有记忆文件，摘要在内存里；传 `memory_dir=` 则在你的目录下开启两者。
- `clear_history()` **不**清除记忆，`Agentao.clear_memory()` 才清除；请检查 `result.ok`。
- 每个租户需要自己的 `memory_manager=`；需要长期记忆时，还要自己的 `memory_dir=`。

→ 下一节：[5.6 系统提示词定制](./6-system-prompt)
