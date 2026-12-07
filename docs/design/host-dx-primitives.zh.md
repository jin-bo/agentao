# 宿主嵌入易用性原语（折中收敛版）：函数工具适配器 + 白名单配方

**状态：** 草案（2026-12-07 评审修订，折中路线）。未批准，尚未实施任何代码。证据引用自 `main` @ `01adb6b1`。
**读者：** 决定是否落地 F9 函数工具适配器与嵌入指南配方的 Agentao 维护者，以及后续 PR 的评审者。
**英文版：** [host-dx-primitives.md](host-dx-primitives.md)。
**相关文档：**
- [host-api-ergonomics-review.zh.md](host-api-ergonomics-review.zh.md)（F9 函数工具适配器、F6 不动构造函数、F3 稳定导入面）
- [host-tool-allowlist.zh.md](host-tool-allowlist.zh.md)（`enabled_tools` / `disable_tools`）
- [embedded-host-contract.md](embedded-host-contract.md)（`agentao.host` 稳定边界与导入纪律）
- [tool-result-media.zh.md](tool-result-media.zh.md)（媒体返回值独立设计，不在本文范围）

> **2026-12-07 评审收敛说明：** 首稿曾把三件事排成三个 PR（内置工具分组常量、类型安全 `policy` 规则构造器、F9 函数工具适配器）。经对照源码实测复核，本稿收敛为**折中路线**：
> - **砍掉 `agentao.host.policy` 规则构造器**（P1）：[permissions.py:1216-1236](../../agentao/permissions.py) 的 `_matches` 在规则含 `domain` 时会跳过 `args`，且 `allowlist` / `blocklist` 命中任一列表都套用同一条规则的 `action`。多字段构造器会诱导宿主掉进该语义陷阱；权限规则继续使用现有已校验字典（并另记 `validate_permission_rules` 组合校验隐患）。
> - **砍掉公开工具分组常量**（P2）：`READ_ONLY_TOOLS` 只是名称集合，而 `enabled_tools` 会保留 `extra_tools` 和 `mcp_*`（[registry.py:232](../../agentao/tooling/registry.py)），实际 `permission_mode="read-only"` 是在调用期逐个检查 `tool.is_read_only`（[tool_planning.py:721](../../agentao/runtime/tool_planning.py)）。把名称集合称作只读容易被误当权限边界；改在嵌入指南里给出 4 个本地文件读取工具的复制即用配方，零新增公开常量。
> - **保留并收紧唯一的代码交付：F9 `tool_from_function`**（单文件、单 PR）：吸纳评审的 P1（校验错误剥离原始输入值）与 P2（只收带类型标注的普通 `def`/`async def`，返回值收窄为 `str` 或严格可 JSON 序列化的 `dict`/`list`，不用 `default=str`）。

---

## 1. 目标与非目标

**目标：** 只用**一个薄工厂函数 + 一段指南配方**，补齐 Python 宿主嵌入时最高频的样板痛点（每接一个业务函数都要写 ~30 行 `Tool` 子类 + 手写 JSON Schema），同时避免引入任何新语义陷阱或公开面膨胀：

| # | 交付项 | 形式 | 预估改动 |
|---|---|---|---|
| **1** | `tool_from_function`（F9） | `agentao/tools/function.py` + `agentao.host` 懒导出 | ~100 行代码 + 单测 |
| **2** | 本地只读白名单配方 | 嵌入指南补充 `enabled_tools={"read_file", "list_directory", "glob", "search_file_content"}` 配方，并写明它不是权限边界 | 纯文档 |

**非目标（严格防过度设计）：**
- **不做公开工具分组常量**（`FS_READ_TOOLS` / `READ_ONLY_TOOLS` 等）——指南配方足够。
- **不做 `policy` 规则构造器**——继续用现有 `PermissionEngine(rules=[...])` 字典。
- **不改 `Agentao.__init__` 签名**（F6）、**不改 `PermissionEngine` / `ToolExecutor` / `NullTransport`**（F1）。
- **不涉及媒体工具返回值**（`tool_from_function` 始终产出 `str`，媒体见 [tool-result-media.zh.md](tool-result-media.zh.md)）。
- **不做 `@tool_from_function` 装饰器重载、进程内 Python Hook 或 `ToolContext`**。
- **不改任何 replay / `HostEvent` / ACP JSON Schema**。

### 端到端使用效果（落地后）

```python
from pathlib import Path
from agentao import Agentao
from agentao.host import tool_from_function
from agentao.transport import SdkTransport

def get_ticket(ticket_id: str) -> dict[str, str]:
    """Fetch a support ticket by ID."""
    return {"id": ticket_id, "status": "open"}

# 仅保留 4 个本地读文件内置工具（工具可见性）；权限边界仍由 permission_mode + transport 负责
LOCAL_READ_RECIPE = {"read_file", "list_directory", "glob", "search_file_content"}

with Agentao(
    working_directory=Path("/srv/app"),
    api_key="...", base_url="...", model="...",
    enabled_tools=LOCAL_READ_RECIPE,
    extra_tools=[tool_from_function(get_ticket, is_read_only=True)],
    permission_mode="read-only",
    transport=SdkTransport(confirm_tool=lambda *_: False),
) as agent:
    reply = agent.chat("Check ticket T-42 and inspect README.md.")
```

> 说明：`enabled_tools` 只筛内置与 agent 工具，不筛 `extra_tools` 与 `mcp_*`；示例中把 `get_ticket` 标为 `is_read_only=True` 并配合 `permission_mode="read-only"`，让工具可见性与调用期只读闸门各自承担清晰职责，不混用死规则。

---

## 2. 极简设计：F9 `tool_from_function`

### 2.1 落点与导入分层

* 实现放在 `agentao/tools/function.py`；
* 在 [agentao/host/__init__.py](../../agentao/host/__init__.py) 加入 `_LAZY_TOOL_EXPORTS`（复用 `Tool` / `AsyncToolBase` / `RegistrableTool` 同一套 PEP 562 `__getattr__` + `if TYPE_CHECKING:` + `__dir__` + `__all__`），保证 `import agentao.host` 依然不加载 `agentao.tools` 与运行时栈（通过 `tests/test_import_layering.py` 和 `mypy --strict --package agentao.host`）。

### 2.2 公开签名

```python
def tool_from_function(
    fn: Callable[..., Any],
    *,
    name: str | None = None,
    description: str | None = None,
    is_read_only: bool = False,
    requires_confirmation: bool = False,
    copies_to_subagents: bool = False,
) -> RegistrableTool: ...
```

**刻意不做装饰器重载：** `extra_tools=[tool_from_function(fn, ...)]` 让原函数 `fn` 保持为普通可单测的 Python 函数，且 `mypy --strict` 无需维护多组 `@overload`。

### 2.3 规则与边界（全部收紧）

1. **只接收普通 `def` / `async def`（首版收窄）**
   * `inspect.iscoroutinefunction(fn)` → 返回 `AsyncToolBase` 子类实例；普通函数（`inspect.isfunction(fn)`）→ 返回 `Tool` 子类实例。
   * 非函数对象（如未解包的可调用类实例、C builtin）首版直接抛 `TypeError`，需要状态/资源/生命周期的工具仍写 `Tool` / `AsyncToolBase` 子类。

2. **名称与描述 fail-fast**
   * `name` 默认取 `fn.__name__`；`<lambda>` 或空白名称未显式传 `name=` 时抛 `ValueError`；
   * 拒绝保留名：`name.startswith("mcp_")`、`name in ToolRegistry._PLAN_ONLY_TOOLS`、`name == "run_shell_command"`（TOOL-01 要求 `ShellSpecProvider`，普通函数无法提供）；
   * `description` 默认取 `inspect.getdoc(fn)`；二者皆空时抛 `ValueError`。

3. **参数签名与 Schema 生成（全员须有类型标注）**
   * 使用 `inspect.signature(fn)` + `typing.get_type_hints(fn, include_extras=True)`；
   * 拒绝位置限定参数（`/`）、`*args`、`**kwargs`，以及**缺少类型标注的参数**（均在构造期抛 `TypeError`），防止发给模型无约束的 `{}` schema；
   * 基于核心依赖 Pydantic v2 `create_model(..., __config__=ConfigDict(extra="forbid"))` 构建参数模型；
   * `model_json_schema()` 仅移除低风险的顶层与属性级 `title`，**保留 `$defs` / `$ref`**（除非未来实测确认某线路或供应商拒绝）。

4. **调用期校验失败：抛异常，且省略原始输入值（评审 P1）**
   * 执行 `fn` 前用同一 Pydantic 模型校验 `kwargs`；
   * 捕获 `ValidationError`，通过 `exc.errors(include_input=False, include_url=False)` 仅提取每个错误的字段路径（`loc`）与错误类型/摘要（`type` / `msg`），构造简洁的 `ValueError` 抛出（例如 `"Invalid arguments: ticket_id: string_type"`）；
   * 不改执行器，直接复用 [tool_executor.py:586-588, 657-662, 804-806](../../agentao/runtime/tool_executor.py)：记录 `status="error"`、触发 `PostToolUseFailure`，同时避免把模型传入的长文本或敏感 `input_value` 以及 pydantic 文档 URL 回显进错误文本、日志与 hook 载荷。

5. **返回值严格规范化为 `str`（评审 P2，绝不用 `default=str`）**
   * `isinstance(val, str)` → 原样返回；
   * `isinstance(val, (dict, list))` → `json.dumps(val, ensure_ascii=False)`（**不传 `default=str`**，内部若含不可 JSON 序列化的对象会抛 `TypeError`）；
   * 其它任意返回类型（如 `None`、忘了 `await` 的 coroutine、句柄/自定义对象）→ 直接抛 `TypeError`，经执行器走 `status="error"` 错误路径，绝不把意外对象静默转成 `"<...>"` 当成功结果。

6. **安全属性与子代理隔离（fail-closed）**
   * `is_read_only`、`requires_confirmation`、`copies_to_subagents` 均为 keyword-only 且默认 `False`，绝不按函数名或类型推断；
   * `copies_to_subagents=True` 时，`copy.copy(tool)` 返回独立包装实例（满足 SUB-03，不会返回 `self`）；文档必须写明：**浅拷贝仅隔离工具包装实例，不隔离函数闭包捕获的可变状态**。

---

## 3. 实施计划（单个小 PR）

本设计压缩为**一个独立、可随时批准或继续按需门控的小 PR**：

### 改动文件
1. **新增 `agentao/tools/function.py`**（~100 行）：实现 `tool_from_function` 及同步/异步两个内部包装类（`_SyncFunctionTool(Tool)`、`_AsyncFunctionTool(AsyncToolBase)`）。
2. **更新 `agentao/host/__init__.py`**：将 `tool_from_function` 加入 `_LAZY_TOOL_EXPORTS`、`if TYPE_CHECKING:` 和 `__all__`。
3. **新增 `tests/test_function_tool.py`**，覆盖：
   * 普通 `def` → `Tool`、`async def` → `AsyncToolBase`；
   * Schema 生成：基础类型、默认参数、`Literal`、嵌套 `BaseModel` 保留 `$defs`、去除 `title`；
   * 构造期拒绝：非函数、缺少参数注解、`*args`/`**kwargs`/positional-only、未命名 `<lambda>`、无描述、保留名（`run_shell_command`、`mcp_*`、`plan_save`）；
   * 校验错误经 `ToolExecutor`：记录 `status="error"`、触发 `PostToolUseFailure`，且**错误文本和 `TOOL_COMPLETE.error` 不包含无效原始输入值**；
   * 返回值规则：`str` 原样透传、纯 JSON `dict`/`list` 正常编码；含不可序列化成员的 `dict`、返回 `None` / coroutine / 自定义对象均抛 `TypeError` 记为 `status="error"`；
   * 子代理隔离：默认不下放；`copies_to_subagents=True` 时子代理拿到独立实例且通过 SUB-03。
4. **更新 `tests/test_host_typing.py`**：在下游 `--strict` 消费测试里覆盖 `from agentao.host import tool_from_function`。
5. **文档与变更记录**（双语同步）：
   * `docs/reference/host-api.md`（新增 `tool_from_function` 导出条目）；
   * `docs/guides/embed-for-agents.md`（补充 `tool_from_function` 用法，以及本地只读 4 工具名白名单配方 + “白名单不是权限边界”提示）；
   * `developer-guide/{en,zh}/part-5/1-custom-tools.md`（补充函数工具小节，并注明闭包可变状态不会被浅拷贝隔离）；
   * `docs/design/host-api-ergonomics-review{,.zh}.md`（标记 F9 已实施）；
   * `CHANGELOG.md` `[Unreleased]`。

### 验收门禁
* `uv run python -m pytest tests/test_function_tool.py tests/test_import_layering.py tests/test_host_typing.py tests/test_subagent_host_tool_declaration.py`
* `uv run python -m pytest tests/`
* `uv run mypy --strict --package agentao.host`
* `uv run ruff check .`
* `(cd developer-guide && npm run docs:build) && python3 scripts/check_guide_anchors.py developer-guide`

---

## 4. 评审顺带发现的独立隐患（不在本 PR 范围）

* **`permissions.py` 规则组合静默短路**：`validate_permission_rules` 目前允许同一条规则同时包含 `domain` 和 `args`（或同时包含 `allowlist` 和 `blocklist`），但 `_matches`（[permissions.py:1221-1236](../../agentao/permissions.py)）会在 `domain` 分支直接返回、跳过 `args`，且两个列表命中任一都套用同一个 `action`。是否收紧 `validate_permission_rules` 属独立权限引擎议题，不与本 PR 耦合。
