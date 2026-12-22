# 6.4 多租户隔离与文件系统

> **本节你会学到**
> - 跨租户串数据的典型模式（几乎都是配置问题，不是代码 bug）
> - 三层 FS 隔离：`working_directory` → 用户命名空间 → 容器/虚机
> - 上线前确认租户安全的检查清单

多租户 Agent 嵌入最容易出的安全事故：**数据串租户**。根源往往不是代码漏洞，而是**共享了同一个 `working_directory`** 或**共享了进程级资源**。

## 黄金规则：一会话 = 一目录 = 一实例

```
❌ 错误：共享 cwd
┌─────────────────────────────────┐
│   进程                           │
│  ┌───────────┐  ┌───────────┐   │
│  │ agent_A   │  │ agent_B   │   │
│  │  ↓        │  │  ↓        │   │
│  │ Path.cwd()│◄─┤ Path.cwd()│   │
│  └───────────┘  └───────────┘   │
│        └────────────────┘        │
│   读到对方的 .agentao/memory.db  │
└─────────────────────────────────┘

✅ 正确：显式隔离
┌─────────────────────────────────┐
│   进程                           │
│  ┌───────────┐  ┌───────────┐   │
│  │ agent_A   │  │ agent_B   │   │
│  │ cwd=/A    │  │ cwd=/B    │   │
│  └───────────┘  └───────────┘   │
│      ↓              ↓            │
│  /data/tenant-A  /data/tenant-B │
└─────────────────────────────────┘
```

**强制要求**：构造 Agent 时**必须**显式传 `working_directory=Path(...)`。不要省略，不要相信默认。

## 目录布局模板

### 模板 A · 按租户分目录

```
/data/
├── tenant-acme/
│   ├── AGENTAO.md            ← acme 的项目说明
│   ├── .agentao/
│   │   ├── memory.db          ← 记忆
│   │   └── mcp.json           ← MCP 配置（仅可新增 —— 见下方 warning）
│   ├── skills/                ← 技能
│   └── workspace/             ← Agent 可写临时区
├── tenant-globex/
│   └── ...
```

构造时：

```python
agent = Agentao(working_directory=Path(f"/data/tenant-{tenant.id}"))
```

**好处**：所有目录锚定的配置（记忆、MCP 增量服务器、技能、项目说明）自动按租户隔离，**代码里不用写 tenant_id 过滤逻辑**。

::: warning 权限不在这里
租户目录下**没有 `permissions.json`**。引擎故意忽略 `<wd>/.agentao/permissions.json`（一条 checked-in 的 allow 规则会越权所有租户）。要做按租户的权限策略，请编程构造 `PermissionEngine` 注入：

```python
engine = PermissionEngine(
    project_root=Path(f"/data/tenant-{tenant.id}"),
    user_root=None,  # 不加载任何文件
)
engine.add_loaded_source(f"injected:tenant-{tenant.id}")
# ... 通过你自己的层应用租户特定规则 ...
agent = Agentao(
    working_directory=Path(f"/data/tenant-{tenant.id}"),
    permission_engine=engine,
)
```

项目级 `mcp.json` 按**仅可新增**加载：租户目录可以声明新 MCP 服务器，但不能覆盖用户级同名条目（冲突时打 warning 并跳过）。

`<wd>/.agentao/sandbox.json` 和 `permissions.json` 一样会被忽略。要做按租户的沙箱，注入 `sandbox_policy=SandboxPolicy(project_root=...)` 并用 `set_enabled(True)` 打开（[6.2](/zh/part-6/2-shell-sandbox#运行时开关)）。
:::

### 模板 B · 临时工作区

每会话创建独立临时目录，会话结束清理：

```python
from pathlib import Path
from tempfile import mkdtemp
import shutil

def make_session_workdir(tenant_id: str, user_id: str) -> Path:
    root = Path(mkdtemp(prefix=f"agentao-{tenant_id}-{user_id}-"))
    # 从租户模板目录拷贝配置
    template = Path(f"/data/tenant-{tenant_id}/template")
    (root / "AGENTAO.md").write_text((template / "AGENTAO.md").read_text())
    shutil.copytree(template / "skills", root / "skills")
    return root

def cleanup_session_workdir(workdir: Path):
    shutil.rmtree(workdir, ignore_errors=True)
```

**好处**：会话结束文件全清，不留痕迹。**代价**：每会话都加载配置，略慢。

## 用户级记忆的陷阱

```python
# 工厂默认接进来的形态——注意 user_store 那条。
from agentao.memory import MemoryManager, SQLiteMemoryStore
agent._memory_manager = MemoryManager(
    project_store=SQLiteMemoryStore.open_or_memory(
        working_directory / ".agentao" / "memory.db"
    ),
    user_store=SQLiteMemoryStore.open(
        Path.home() / ".agentao" / "memory.db"   # ← 这是进程级别的！
    ),
)
```

即便 `working_directory` 隔离好了，`~/.agentao/memory.db` 是**进程级共享**的——两个租户的 Agent 会读写同一个用户级记忆库。

会话摘要也有同样的坑（0.6.0）。默认 `filesystem` 下，`build_from_environment()` 把摘要追加到 `~/.agentao/memory/projects/<name>-<hash12>.sessions.jsonl`，按它解析出的**项目根目录**区分，而不是按 `working_directory`。同一个项目下的租户目录（上层有 `.git` 或带配置的 `.agentao`，例如 `/srv/app/.git` 之下的 `/srv/app/users/alice`）共用一个文件：一个租户的压缩摘要会进到另一个租户的 `<memory-stable>`，在一个租户的会话里执行 `/clear` 或 `/memory clear` 会删掉所有租户的摘要。默认 `filesystem` 下，Markdown 记忆文件（0.6.0）也同样共享：该账户的每个会话都读写 `~/.agentao/memory/user.md`，同一个项目下的租户共用项目记忆文件。各自独立的进程（方案 B）只要共用 `HOME`，也共用这些文件。这是有意的设计——CLI 就是要在项目的各个子目录间共享摘要——所以隔离要由宿主负责：

- **注入 `memory_manager=`**（方案 A）。它的摘要留在它自己的 store 里，配合 `user_store=None` 也避开了进程级的用户库，工厂此时也会关闭 Markdown 记忆文件。只有这个办法能同时隔离三者。如果想让每个租户有自己的记忆文件，再为每个租户传一个 `memory_dir=`。
- **只传自己的 `filesystem=`、不注入 manager 是不够的。** 此时工厂把摘要留在内存里，也关闭 Markdown 记忆文件，但租户仍共用 `~/.agentao/memory.db`。
- **让租户目录不在任何项目之下**，每个租户会有自己的摘要文件和项目记忆文件，但仍共用 `~/.agentao/memory.db` 和 `user.md`。它不能代替注入 manager。

**解决方案 A · 能力注入**（多租户进程内首选）：

```python
from pathlib import Path
from agentao import Agentao
from agentao.memory import MemoryManager, SQLiteMemoryStore

agent = Agentao(
    working_directory=tenant_dir,
    filesystem=YourTenantFS(),          # agentao.capabilities.FileSystem 实现
    memory_manager=MemoryManager(
        project_store=SQLiteMemoryStore.open_or_memory(
            tenant_dir / ".agentao" / "memory.db"
        ),
        # user_store=None 禁用进程级共享的 ~/.agentao/memory.db
    ),
)
```

构造器注入取代私有属性变更（`agent._memory_manager = …`）——在构造时一次性注入，租户之间无共享可变状态。

`FileSystem` 协议（`agentao.capabilities.FileSystem`）涵盖所有文件和搜索工具的 IO。任何符合协议的实现都可以直接替换：把读写委托给容器的 Docker-exec 后端、用于测试隔离的内存虚拟文件系统、或在委托给真实磁盘前记录每次访问的审计代理——无需修改任何工具代码。

> 若要实施**按路径域的写边界**（某些子路径只读），而不只是隔离、重定向或审计 IO，就包一层同一个 `filesystem=` 注入点——见下文[工作区内的只读子路径](#工作区内的只读子路径)。

**解决方案 B · 每租户独立进程**（进程隔离，成本最高）：

用 ACP 模式，每租户起一个 Agentao 子进程。资源开销最大。光有进程边界并不隔离记忆：共用 `HOME` 的子进程共用 `~/.agentao/memory.db` 和上面的摘要文件。要给每个租户独立的 `HOME`（方案 C，每进程一租户）或独立的文件系统环境。自带的 `agentao --acp --stdio` 用 `build_from_environment()` 构建 agent，不接受 `memory_manager=`；只有自己运行 ACP 服务端并传入 `agent_factory` 的宿主，才能给每个租户注入 manager。

**解决方案 C · 按租户改 HOME**（不推荐）：

```python
import os
os.environ["HOME"] = f"/data/tenant-{tenant.id}/home"
agent = Agentao(working_directory=...)
```

影响整个进程的 `Path.home()`——只在每进程一租户时适用（ACP 子进程模型）。**多租户进程内部署中切勿使用。**

## 文件系统写入边界

默认 Agent 可以写任何它通过权限规则允许的路径。**多租户生产**强烈建议：

```json
{
  "rules": [
    {
      "tool": "write_file",
      "args": {"path": "^/data/tenant-${TENANT_ID}/"},
      "action": "allow"
    },
    {"tool": "write_file", "action": "deny"}
  ]
}
```

配合**沙箱**（6.2）双重保险。

### 工作区内的只读子路径

要让 agent 不能写某些子路径（`raw/` 下的原始资料、项目的 `AGENTAO.md`），而 `working_directory` 其余部分照常可写，就包一层 filesystem。安全上最关键的一步由 `PathPolicy.contain_any` 完成：它先跟随末端符号链接再判断目标，所以 `scratch/link -> raw/source.txt` 会被拒；只读根与可写根重叠时，只读优先。只读根按不区分大小写的方式匹配，所以不必事先存在：在 macOS 上，`RAW/x` 无法创建出受保护的 `raw/`。

::: warning 暂定公开
`PathPolicy.contain_any` 是暂定公开（provisional）的 API：可以使用，但它还不属于 `agentao.host` 稳定契约，纳入之前签名可能调整。示例里的 `LocalFileSystem` 从 `agentao.capabilities` 导入，那里同样不属于稳定契约（见嵌入指南的能力注入一节）。
:::

```python
from agentao.capabilities import LocalFileSystem
from agentao.security import PathPolicy, PathPolicyError

class PolicyFileSystem:
    """A FileSystem wrapper that only lets writes land where the rule allows."""

    def __init__(self, inner, *, writable, immutable=()):
        self._fs = inner
        self._rule = (tuple(writable), tuple(immutable))

    def set_policy(self, *, writable, immutable=()):
        # One reference swap: a write sees the old rule or the new one, never half.
        self._rule = (tuple(writable), tuple(immutable))

    def write_text(self, path, data, *, append=False):
        writable, immutable = self._rule
        try:
            PathPolicy.contain_any(path, writable=writable, immutable=immutable)
        except PathPolicyError as e:
            raise PermissionError(str(e)) from e
        return self._fs.write_text(path, data, append=append)

    def __getattr__(self, name):  # reads, listing, stat: unchanged
        return getattr(self._fs, name)

agent = Agentao(
    working_directory=kb,
    filesystem=PolicyFileSystem(
        LocalFileSystem(), writable=[kb], immutable=[kb / "raw", kb / "AGENTAO.md"],
    ),
)
```

所有内置写工具共用同一个 wrapper 实例，所以 `set_policy(...)` 对已经注册的工具也生效。给 `agent.filesystem` 赋一个新 wrapper 则不会生效，因为每个工具保留的是注册时拿到的那个实例。

这个 wrapper 只能**收紧**。它不能让原生 `write_file` 写到 `working_directory` 之外的根，因为工具自己的单根检查在 wrapper 之前就拒绝了那个路径。shell 命令和 `mcp_*` 工具根本不经过 `filesystem`。背景与其余设计见 [`docs/design/host-fs-policy.md`](https://github.com/jin-bo/agentao/blob/main/docs/design/host-fs-policy.md)。`tests/test_fs_policy_wrapper_recipe.py` 用真实的写工具运行这段示例。

### 动态生成规则

rule 文件不支持直接变量展开。要按租户注入 `${TENANT_ID}`，用**程序式权限引擎**：

```python
engine = PermissionEngine(project_root=workdir)
engine.rules.insert(0, {
    "tool": "write_file",
    "args": {"path": f"^{re.escape(str(workdir))}/"},
    "action": "allow",
})
engine.rules.append({"tool": "write_file", "action": "deny"})

agent = Agentao(working_directory=workdir, permission_engine=engine)
```

## MCP 跨租户污染

同一个 MCP 服务器实例**不应被多租户共享**——它可能缓存数据、有连接池、依赖单一凭据。

**正确模式**：每租户独立 MCP 子进程：

```python
agent = Agentao(
    working_directory=workdir,
    extra_mcp_servers={
        "github": {
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-github"],
            "env": {"GITHUB_TOKEN": tenant.github_token},   # 每租户不同
        },
    },
)
```

Agent 关闭时 `agent.close()` 会自动 disconnect MCP 子进程。

如果宿主需要完全掌控 MCP 生命周期——管理服务器启动顺序、共享传输连接池或自定义认证——可以通过 `mcp_manager=` 注入一个已构建好的 `McpClientManager`，而非使用 `extra_mcp_servers=` 的字典合并模式：

```python
from agentao.mcp import McpClientManager

manager = McpClientManager(...)   # 由宿主构建并连接
agent = Agentao(
    working_directory=workdir,
    mcp_manager=manager,           # agent 不启动/停止子进程
)
```

`mcp_manager=` 与 `extra_mcp_servers=` 互斥，同时传入会抛 `ValueError`。

## 温度数据：日志与临时文件

### agentao.log

默认写到 `<working_directory>/agentao.log`——天然按租户分离。**不要**改回写到全局路径（比如 `/var/log/agentao.log`）——会造成多租户日志混杂。

### Python 临时文件

LLM 可能让 Agent 跑 `tempfile.mkdtemp()`——默认写到 `/tmp`，**跨租户可见**。生产建议：

- 容器里 mount 隔离的 `/tmp`（比如 `--tmpfs /tmp` 每容器独立）
- 或在 Agent 环境里强制 `TMPDIR=<working_directory>/tmp`

### MCP 子进程的 cwd

MCP 子进程默认继承父进程的 cwd。如果 Agent 的 working_directory 没正确传到 MCP，也会串租户。Agentao 会在 `extra_mcp_servers` 自动合并 session cwd，但**你写自己的 MCP Server 时**要 respect 传入的环境。

## 数据库 / API 调用的租户边界

这不是 Agentao 的问题，但要讲清楚：**你的业务工具**（自定义 Tool 调数据库 / 调 API）**必须**自己带 `tenant_id` 过滤，不能信任 LLM 传的参数。

```python
class GetUserTool(Tool):
    def __init__(self, db, tenant_id):
        super().__init__()
        self.db = db
        self.tenant_id = tenant_id   # 构造时绑定

    def execute(self, user_id: str, **kw) -> str:
        # ✅ 用构造时的 tenant_id，不用 kwargs 里的
        user = self.db.get_user(user_id, tenant_id=self.tenant_id)
        ...
```

把 `tenant_id` **绑定到 Tool 实例**，不暴露给 LLM——这样 prompt injection 也无法越权。

## 自测清单

部署前**必须**能回答"如果两个租户同时用产品，会不会……"：

- [ ] 读到对方的 AGENTAO.md？（看 `working_directory`）
- [ ] 读到对方的记忆？（看 project + global memory DB 路径、`~/.agentao/memory/user.md`，以及 `~/.agentao/memory/projects/` 下的项目记忆文件和会话摘要文件）
- [ ] 读到对方的权限规则？（看 `PermissionEngine.project_root`）
- [ ] 读到对方的技能？（看 SkillManager 的 3 层）
- [ ] 共享 MCP Server 进程？（看是否 per-session `extra_mcp_servers`）
- [ ] 共享 /tmp？（看容器/隔离）
- [ ] 业务工具能跨租户查？（看 Tool 里有没有 tenant_id guard）
- [ ] 日志混在一起？（看 agentao.log 路径）

## TL;DR

- **一会话 = 一 `working_directory` = 一 `Agentao` 实例**。绝不跨租户复用 agent，哪怕只是一瞬间。
- 三层叠加：每会话 `working_directory`、操作系统用户命名空间、容器/虚机。
- 记忆用户作用域（`~/.agentao/memory.db`）是**进程全局**——多租户场景要禁用，或按 `tenant_id+user_id` 索引。
- 自定义 Tool 在构造时捕获了 `tenant_id` 的，**必须每会话新建**，不能从进程级缓存里复用。

→ [6.5 密钥管理与 Prompt 注入](./5-secrets-injection)
