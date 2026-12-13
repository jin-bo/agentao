# 服务商可能拒绝的 MCP 工具 Schema

状态：实现中。阶段 A 和 B 已实现，尚未发布：B 在 `agentao/mcp/schema_compat.py`，A 在 `scripts/probe_tool_schema_compat.py`（首次线上运行已记录在 §6；据此起草的 §5 第 5 版待评审）。阶段 A 和 B 已通过设计评审。目标版本：0.5.26 交付阶段 A 和 B；阶段 C 有条件进入（§2）。借鉴自 pi-mono `3775f0fa2`（"declarability check"）。
英文版：[mcp-tool-schema-compat.md](mcp-tool-schema-compat.md)。

第 2 版（评审后修订）：
- 规则按端点区分，不按线路区分（D3）。
- 探测改用配对请求，并新增 `inconclusive` 结果（§5）。
- 名字修复不能再绕过排除（D7）。
- 遍历区分 schema 关键字和定义名（§3）。
- 检查与发送用同一份快照（§3）。
- 不可信属性名的输出有上限（D5）。
- 签名推理块的测试覆盖两个方向（§7）。

第 3 版（评审后修订）：
- D7 在用可用工具修复之前，先拒绝任何读作被排除工具的拼写。
- 探测对 `$` 和 `<` 都测顶层和嵌套两种位置，结果按固定顺序判定（§5）。
- 快照的保证收窄，且检查永远不会让注册失败（§3）。
- D10 按子代理自己的模型判定。
- 探测报告只显示端点的主机名。
- Q3 已决定：静态规则表。

第 4 版（评审后修订）：
- D7 先接受精确命中的可用工具名，并把对被排除工具的歧义匹配也算作匹配。
- 新增共享函数回答"是否有任何拼写匹配"，与修复回答的"解析出哪一个工具"分开。
- 错误文本里的 URL 同样脱敏。
- `empty` 组的判定不用子串匹配。
- 只有两种位置都探测过的类别才能支撑阶段 C 的规则（§5）。

第 5 版（草稿，首次线上探测后，2026-12-12；尚未评审）：
- Anthropic 的拒绝报错从不点名属性，只给出 `properties` 映射的路径和名称约束，所以 §5 新增第二条判为 `rejected` 的途径（规则 3b）。
- Anthropic 只检查顶层属性名，所以证据支持时，规则可以只限顶层；每个类别都改为两种位置都探测（共十组）。
- §6 记录这次运行。

## 1. 问题

Agentao 把 MCP 工具的 `inputSchema` 原样发给模型：

- `mcp/tool.py:142–151` 返回服务器给的 schema，只在缺少时补上 `"type": "object"`。
- `tools/base.py:378–397`（`ToolRegistry.to_openai_format`）把所有已注册工具放进请求。
- 各线路适配器原样转发 `parameters`（Anthropic：`llm/_anthropic_messages.py:440–454`）。

pi-mono 记录过：只因为一个工具含有 `$vectorSearch`、`StartTime<` 这类参数名，Anthropic 就拒绝了**整个请求**，即使模型根本不打算调用这个工具。一个 MCP 服务器带了这样的 schema，会让会话里的每个请求都失败。

本地已验证的部分：用 Python MCP SDK 构造三个工具（`q`、顶层 `$vectorSearch`、嵌套 `filter.StartTime<`），它们都原样进入了 Anthropic 请求体。拒绝本身还没有对线上 API 复现。

工具**名**不在本问题之内：`mcp/tool.py` 已经清洗工具名，并限制在 64 个字符以内（`MAX_TOOL_NAME_LEN`）。本设计只处理 **schema 里的属性名**。

## 2. 0.5.26 的范围

工作分三个阶段，前一阶段完成后才进入下一阶段。

| 阶段 | 内容 | 是否改变行为 | 0.5.26 |
|---|---|---|---|
| A | 探测脚本：询问各端点是否接受各类属性名（§5），结果记录在 §6 | 否 | 是 |
| B | 注册时检查每个 MCP 工具的 schema，发现的问题写入 `agentao.log` 和 `/mcp verbose` | 否（只报告） | 是 |
| C | 只在已证实会拒绝的端点上（D3），把工具排除出请求 | 是 | 只有测到拒绝，**且**按证据重新评审过 D3、D6、D7 才进入 |

没测过的组合、探测结果为接受的组合、结果为 `inconclusive` 的组合，都只报告。0.5.26 不会为了赶版本降低阶段 C 的证据要求。

## 3. 检查规则

纯函数 `agentao/mcp/schema_compat.py::find_undeclarable(schema) -> tuple[Finding, ...]`，不从 runtime 导入任何东西。

**规则。** `re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)` 匹配即可声明。用 `fullmatch`，不用 `match` 加 `$`：`$` 在末尾换行符之前也能匹配，`"q\n"` 会被漏掉。字符集取自 pi，这里只用作**报告**阈值，不当作服务商会拒绝的证据。

**遍历。** 不照搬 pi 的 `isMcpInputSchemaDeclarable`。它在任何位置遇到 `const`、`enum`、`default`、`examples` 都跳过，所以**名为** `default` 的定义也被跳过了。用 pi 的代码实测，以下位置的不合规属性都没被发现：`$defs.default`、`$defs.enum`、`$defs.const`、`$defs.properties`，以及 `patternProperties.default`。这里的遍历区分三种上下文：

| 上下文 | 位置 | 遍历的做法 |
|---|---|---|
| schema 节点 | 根节点；名称→schema 映射的每个值；`items`、`additionalProperties`、`not`、`if`、`then`、`else`、`contains`、`propertyNames`、`unevaluatedItems`、`unevaluatedProperties`；`allOf`、`anyOf`、`oneOf`、`prefixItems` 以及列表形式 `items` 的每个元素 | 读取它的关键字。布尔 schema（`true` / `false`）没有可检查的内容 |
| 名称→schema 映射 | `properties`、`$defs`、`definitions`、`patternProperties`、`dependentSchemas` | 每个值是一个 schema 节点。**只有 `properties` 的键是属性名，需要检查。** `$defs` / `definitions` 的键是定义名，`patternProperties` 的键是正则表达式，两者都不会作为属性名发出 |
| 数据 | `const`、`enum`、`default`、`examples` 以及任何未知关键字 | 不遍历 |

未知关键字按数据处理，因此恰好含有 `properties` 键的厂商扩展字段不会被误报。`$ref` 不解析：本地 `$ref` 指向 `$defs`，遍历本来就会走到；远程 `$ref` 从不抓取。

遍历用显式栈迭代实现，最多下探 64 层 schema。更深的 schema 只记一条 `too_deep`，不再往下检查。525 层的 schema 能通过 Python 的 JSON 解析和 SDK 的构造，但会让递归遍历或 `copy.deepcopy` 抛出 `RecursionError`。

**结果。** `Finding(path, name, category)`。`path` 是分段的元组，例如 `("properties", "filter", "properties", "StartTime<")`、`("$defs", "Range", "properties", "end<")`，只在显示时才格式化为 JSON Pointer（RFC 6901，`/properties/filter/properties/StartTime<`）。这样，一个字面上就叫 `filter.StartTime<` 的属性不会和两层嵌套混淆。`category` 取以下之一：

| 类别 | 含义 |
|---|---|
| `other_char` | 含 `[A-Za-z0-9_.-]` 以外的 ASCII 字符；结果里记下具体是哪些字符 |
| `non_ascii` | 含非 ASCII 字符 |
| `too_long` | 超过 64 个字符 |
| `empty` | 空字符串 |
| `too_deep` | 不是名字问题：schema 嵌套超过遍历上限，该工具记为未检查 |

一个名字可能同时属于多个类别，每个类别都报告。这些类别用于**报告**。阶段 C 的规则更窄：只覆盖证据涉及的那个类别，或对 `other_char` 只覆盖证据涉及的那几个字符（§5）。

**同一份快照。** 现在的 `McpTool.parameters` 直接返回 SDK 里的字典，修改它会影响下一次请求（已用真实 SDK 验证）。所以包装器在构造时对 schema 做一份私有拷贝，`find_undeclarable` 和 `parameters` 都读这份拷贝，SDK `Tool` 对象上的修改再也影响不到两者。保证比"检查结果始终对应实际发送的 schema"要窄：`parameters` 返回的就是这份私有拷贝本身，不是新副本，而 `to_openai_format()`（`tools/base.py:183–192`）把这个对象原样放进请求列表。所以调用方如果修改返回的字典或请求列表，发送的内容会变，检查结果却不变。这是一条内部只读约定：agentao 自己的代码不这样做，docstring 里写明，并有测试固定"构建并转换请求后快照不变"。每次返回新副本的方案没有采用，因为那样每次请求都要深拷贝所有 MCP schema。schema 变化只能通过注册生效：刷新会构造新的 `McpTool`。

**检查永远不会让注册失败。** 阶段 B 不改变行为，它内部的失败也不能改变行为。拷贝或遍历抛出异常时，包装器保留原来的字典（与现在相同），把该工具记为未检查，在 `agentao.log` 记一条警告，注册继续。阶段 C 中，未检查的工具按可声明处理。

## 4. 决策

| # | 决策 | 理由 |
|---|---|---|
| D1 | 永不改写属性名 | 服务器只认它自己的名字。改了名的参数会改变调用的含义，或在服务器端失败 |
| D2 | 每个类别、以及 `other_char` 中的每个字符，单独判定。`$` 被拒，不说明 `:` 或 `non_ascii` 会被拒 | 有的服务商接受非 ASCII 参数名。按比证据更宽的规则排除，会让本来能用的工具不可用 |
| D3 | **线路选择不变；兼容性按端点区分**，键为 `(api_format, base_url, model)`，与工具图片闩锁现有的键相同（`runtime/chat_loop/_runner.py:1824`，`_tool_image_latch_key`）。规则从不作用于未证实拒绝的键。以 `anthropic-messages` 访问、但没探测过的网关只报告 | `llm/CLAUDE.md` 禁止从 URL、服务商名或模型名推断**线路**，但不禁止按端点记录**已证实的能力**，图片闩锁就是这样做的。按线路定规则，会在接受这些工具或从没测过的网关上也排除它们 |
| D4 | 检查在注册工具的地方运行，即 `tooling/mcp_tools.py::_register_entries`，首次注册和刷新共用这一处。检查本身从不触发 `tools/list` | 只有声明了 `"refresh_tools": true` 的服务器才会被重新列出（`mcp-tool-list-changed.md` D1）。兼容性检查不能自己打开动态刷新 |
| D5 | 阶段 B 在两处报告，都把属性名当作不可信文本。**`agentao.log`**：注册时每个受影响的工具一条警告，控制字符转义，保证一条警告只占一行。**`/mcp verbose`**：每个受影响的工具一行，经过现有的 `cli/commands/mcp_verbose.py::_clean`，它已经去掉终端控制字符并调用了 `rich.markup.escape`，不要再转义一次。两处都把路径截到 120 个字符、每个工具最多列 5 条，并注明省略了几条。启动时不往控制台打印 | 这些名字是服务器公开的，但仍可能含换行、终端控制序列、Rich 标记或超长字符串。对 `_clean` 的输出再 `escape` 一次，会把反斜杠显示出来。只报告的阶段不应给每个会话添噪音 |
| D6 | 阶段 C：`McpTool.declarable(key) -> bool` 根据 `schema_findings` 和该 `key` 下记录的规则作答。`ToolRegistry.to_openai_format` 新增 `key=` 参数，不可声明的工具不放进列表。所有调用方都传这个参数：`_runner.py:471`、`_runner.py:559`、`agent.py:2000` | 一个判定函数，只在构建请求工具列表的那一处读取。`/provider` 或 `/model` 切换会改变键，下一次请求即生效 |
| D7 | 阶段 C：**精确命中可用工具名时一律接受；拼出任一被排除工具的名字（包括歧义匹配）一律拒绝；不会越过被排除工具修复到可用工具上。** `ToolRunner.normalize_tool_calls`（`runtime/tool_runner.py:226–247`，写入历史前）和 planner（`runtime/tool_planning.py:577–592`）共用以下顺序：（1）清洗模型返回的名字。（2）若它精确命中一个已注册工具：该工具在当前键下可用就直接采用，被排除就拒绝。（3）否则，若 `spells_any(name, excluded_names)` 为真，拒绝。（4）否则，只针对可用工具，照现有方式用 `repair_tool_name` 修复。被拒绝的调用保留原名，返回的结果写明该工具在本端点不提供。`ToolRegistry.get` 的"未找到"消息（`tools/base.py:357–368`）只列当前键下提供的工具。`spells_any` 是 `runtime/name_repair.py` 里的新函数，与 `repair_tool_name` 共用候选生成：被问名字的各级拼写，以及目标名字的变体索引，都提取到同一个辅助函数里，两者不会走样。只要有**任何**命中就返回 `True`，包括两个目标名字共用同一个键的情况。`repair_tool_name` 行为不变，由现有测试固定 | 每一步都对应一个已验证的案例（省略公共前缀 `mcp_demo_`）。第 2 步放在最前，是因为精确的可用工具名必须能用：`deploy_tool` 可用、`deploy` 或 `deployTool` 被排除时，调用 `deploy_tool` 正是请求里提供的工具，但拿被排除的名字去修复，会把它读成 `deploy` / `deployTool`。第 3 步不能用 `repair_tool_name(...) is not None`，因为 `None` 既表示"没有匹配"，也表示"有歧义"：`Deploy_tool` 和 `DEPLOY_TOOL` 都被排除时，它对 `deploy_tool` 返回 `None`，接着针对可用的 `deploy` 修复，就会执行 `deploy`。只检查修复*结果*也不够：`deploy` 可用、`deployTool` 被排除时，去后缀（`runtime/name_repair.py:144–166`）的优先级高于反向规范化（`:169–190`），不论拿完整注册表还是只拿可用工具，`repair_tool_name("deploy_tool", …)` 都返回 `deploy`。第 3 步按失败即拒绝处理：一个本来也可能指可用工具的拼写会被拒绝，模型随后可以用精确名字调用那个工具，第 2 步会接受它 |
| D8 | 被排除的工具在该端点上**完全不可用**。`/mcp verbose` 和 `agentao.log` 的警告用这几个字直说 | pi 还能从 code mode 调用这类工具；Agentao 没有 code mode，这不是降级，是工具没了 |
| D9 | 权限规则不变。`permissions.json` 里指名被排除工具的规则匹配不到任何调用，这不是错误 | 没有调用到达权限引擎，规则无事可判 |
| D10 | 子代理共享父代理的 `McpTool` 实例及其 `schema_findings`，但按**自己的**键判定 | 子代理继承父代理的线路和端点，但它的定义可以覆盖模型（`agents/tools/_wrapper.py:689–700`）。按 D3，父子代理对同一工具可能得出不同结论。`declarable()` 把键作为参数，不存储键，所以子代理的 runner 传入子代理自己的 `(api_format, base_url, model)` |
| D11 | 排除不会在会话中途新增让 `tools` 数组变化的时机。它只在注册、刷新、provider 或模型切换时生效，这三处本来就会改变数组或 thinking 状态 | `tools` 数组一变，prompt cache 就要重来。对把 thinking 块绑定到前缀的 Anthropic 模型，它还可能让重放的签名推理块被拒绝（`llm/_anthropic_messages.py:119–127`，已有恢复逻辑）。模型或 provider 切换本来就会清除 thinking 产物（`runtime/model.py::purge_thinking_artifacts`） |

## 5. 阶段 A：探测脚本

`scripts/probe_tool_schema_compat.py` 沿用现有 `scripts/measure_prompt_cache.py` 的做法：

- **会花钱。** 不带 `--yes` 时只打印计划，不发任何请求。

**请求路径。** 脚本用线路适配器构建请求，转换是真实的；但发送时**绕过 `LLMClient` 的重试循环和 `repair_request`**（`llm/client.py:881`），因为修复或重试会改变被测的内容。每次尝试都记录 HTTP 状态码和错误正文。

**配对组。** 每组是一对结构完全相同的请求，只替换被测的名字。每个类别都探测两种位置，这样每个类别都有自己的证据，说明端点在哪一层做检查：

| 组 | 对照名 | 测试名 | 结构 |
|---|---|---|---|
| `other_char` `$`，顶层 | `vectorSearch` | `$vectorSearch` | 一个工具，一个字符串属性 |
| `other_char` `$`，嵌套 | `filter.vectorSearch` | `filter.$vectorSearch` | 一个工具，对象属性 `filter` 下一个字符串属性 |
| `other_char` `<`，顶层 | `StartTime` | `StartTime<` | 一个工具，一个字符串属性 |
| `other_char` `<`，嵌套 | `filter.StartTime` | `filter.StartTime<` | 一个工具，对象属性 `filter` 下一个字符串属性 |
| `non_ascii`，顶层 | `query` | `查询` | 一个工具，一个字符串属性 |
| `non_ascii`，嵌套 | `filter.query` | `filter.查询` | 同 `<` 嵌套 |
| `too_long`，顶层 | 64 个字符 | 65 个字符 | 一个工具，一个字符串属性 |
| `too_long`，嵌套 | `filter.` + 64 个字符 | `filter.` + 65 个字符 | 同 `<` 嵌套 |
| `empty`，顶层 | `q` | `""` | 一个工具，一个字符串属性 |
| `empty`，嵌套 | `filter.q` | `filter.""` | 同 `<` 嵌套 |

每个请求的提示都是 "Reply with OK"，`max_tokens` 取小值，`tool_choice` 保持默认。

**每组的结果。** 按以下顺序判定，先满足的规则生效：

1. **`inconclusive`：** 对照失败，或任一请求遇到 429、5xx、超时、网络错误，或者错误**没有**点名被测属性、且读来是限流、额度、计费、凭据或模型不存在的错误。后几类按具体短语匹配，不按单个词匹配，因为 schema 拒绝也可能出现"not supported""permission"之类的词。点名了被测属性的 400 / 422 一律视为与 schema 有关，不论其他措辞。
2. **`accepted`：** 对照和测试请求都成功。
3. **`rejected`：** 对照成功，测试请求两次都以同一个 400 或 422 失败，且两次的错误文本满足以下**之一**：
   - **a. 点名了被测属性**或它的 JSON 路径。`empty` 组的属性名是空字符串，用子串判断会在任何文本里"找到"它。该组只认明确说明属性名为空的错误，或末段为空的结构化错误路径。
   - **b. 指向被测那一层的属性名约束。** 两次文本都 (i) 给出**被测深度**上 `properties` 映射的错误路径：顶层组要求路径以 `input_schema.properties`（或该线路的等价写法，如 `parameters.properties`）结尾，后面不再有 `properties` 段；嵌套组要求路径继续进入 `properties.filter.properties`。并且 (ii) 说明了对属性**名或键**的约束：出现 "property key(s)" 或 "property name(s)"，并伴有 "pattern"、"match" 或 "must"，或者直接引用了正则字符串。单元格显示 `rejected (constraint)`，便于和 3a 区分。
4. **`inconclusive`：** 其余所有情况，包括既没点名被测属性、也没指向被测那一层名称约束的 schema 类错误。

为什么规则 3b 的证据足够：对照和测试只差一个属性名，别的完全相同。对照成功，测试两次失败，状态码和文本完全一样。文本把错误定位到恰好那一层的 `properties` 映射，并说明是名称约束。端点不复述出错的名字，是报告不完整，不是原因不明。规则 3b 仍然拒绝两种更弱的情况：错误指向别的层级，以及只说"invalid tool schema"、没有说明名称约束的笼统错误。这两种都仍是 `inconclusive`。

脚本输出一张 Markdown 表，直接贴进 §6。表中记录日期、SDK 版本，拒绝时还记录状态码和错误信息的前 200 个字符。报告里端点只显示协议和主机名，去掉用户信息、路径和查询参数，因为兼容网关可能在其中带凭据或租户信息。完整的 `base_url` 只用于规则键（D3），从不打印。错误文本依次经过四步：（1）文本里的每个 URL 都缩减为协议和主机名，与端点列相同，因为网关可能回显完整的 `base_url`，而 `security/secret_scan.py::redact` 只匹配已知的凭据格式，识别不了任意的用户信息、路径和查询参数；（2）`redact`；（3）去掉控制字符；（4）为表格单元格转义 `|`。

**采纳规则。** 只有 `rejected`（无论按 3a 还是 3b）能支撑一条规则。规则的范围严格等于证据覆盖的范围：

- 探测时的键 `(api_format, base_url, model)`（D3）；
- 测过的类别；对 `other_char` 只覆盖测过的那个字符（D2）；
- **位置，按每个类别自己的一对结果决定：**

| 顶层 | 嵌套 | 规则 |
|---|---|---|
| rejected | rejected | 任意位置 |
| rejected | accepted | **只限顶层** |
| accepted | rejected | 无（只报告）：没有证据说明这种端点如何遍历 schema |
| 任一为 `inconclusive` | | 无（只报告） |

  **只限顶层**的规则，只在工具该类别的某条发现直接位于输入 schema 的 `properties` 映射里时（`Finding.path == ("properties", name)`）才排除该工具。更深的名字，比如在 `$defs`、`items` 或组合关键字下，仍然只报告，因为证实被接受的只有 `properties.filter.properties` 这一处，不是所有其他位置。

采纳规则的 PR 在同一次改动里同时加 §6 的结果行和规则条目。

**对代码的影响（不在本草稿的改动范围内）：**
- `scripts/probe_tool_schema_compat.py`：再加三个嵌套组（共十组），`classify` 加规则 3b，新增 `rejected (constraint)` 单元格，表头改为每组一列。
- 阶段 B 的报告：说明每条发现位于哪一层。当前键存在已证实规则时，说明该端点是否已知会在那个位置接受这个名字。对 Anthropic 来说，目前关于嵌套名字的警告，描述的是该端点其实会接受的情况。

## 6. 结果

脚本输出的表格。`tests/test_probe_tool_schema_compat.py` 把它的表头钉在英文版第一行 `| Date |` 上，所以在脚本改动之前，它一直放在 §6 最前面。

| 日期 | 端点 | api_format | 模型 | `$` 顶层 | `$` 嵌套 | `<` 顶层 | `<` 嵌套 | non_ascii | too_long | empty |
|---|---|---|---|---|---|---|---|---|---|---|

**第 1 次运行，2026-12-12。** `--provider CLAUDE`，19 个请求。agentao 0.5.25.dev0，openai 2.24.0，anthropic 1.7.0。"第 4 版结果"一列是脚本按**第 4 版规则**给出的判定；最右一列是按本草稿规则 3b 会得到的结果。这次没有探测嵌套的 `non_ascii`、`too_long`、`empty`。

| 日期 | 端点 | api_format | 模型 | 组 | 第 4 版结果 | 按规则 3b |
|---|---|---|---|---|---|---|
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `$` 顶层 | inconclusive（400 ×2，未点名属性） | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `$` 嵌套 | accepted | accepted |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `<` 顶层 | inconclusive（400 ×2，未点名属性） | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `<` 嵌套 | accepted | accepted |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | non_ascii 顶层 | inconclusive（400 ×2，未点名属性） | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | too_long 顶层 | inconclusive（400 ×2，未点名属性） | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | empty 顶层 | inconclusive（400 ×2，未点名属性） | rejected (constraint) |

所有拒绝的报错文本都相同，每组两次：

```text
400 invalid_request_error: tools.0.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}$'
```

这次运行说明：
- **该端点只检查顶层属性名。** `$` 和 `<` 在顶层被拒，放到下一层的 `filter.properties` 里就被接受。错误路径 `input_schema.properties` 说明的也是这一点。
- **它的约束就是 pi 用的那个正则。** 报错原样引用了 `^[a-zA-Z0-9_.-]{1,64}$`，与 §3 对顶层映射的报告规则一致。

**本草稿评审通过后，这次运行可支撑的规则**，键为 `(anthropic-messages, https://api.anthropic.com, claude-sonnet-5-5)`：
- `other_char` `$`：只限顶层。
- `other_char` `<`：只限顶层。
- `non_ascii`、`too_long`、`empty`：暂无。它们在顶层被拒，但嵌套配对还没探测（第 2 次运行）。

已证实规则：无。采纳要等第 5 版评审通过，再用全部十组跑第二次。

## 7. 测试

- **探测脚本（离线）：**
  - 不带 `--yes` 时不发任何请求（用一个任何调用都会失败的 transport 验证）。
  - §5 判定顺序的每一条都判得对，包括重叠情况：对照失败而测试成功（`inconclusive`），以及两次 429、错误文本提到 `parameters`（`inconclusive`）。
  - 报告里的端点去掉了用户信息、路径和查询参数；错误文本里的 `|` 和控制字符已转义。
  - 回显了完整 `base_url`（用户信息、租户路径、查询参数）的错误文本，输出里只剩协议和主机名。
  - `empty` 组里没有说明属性名为空的错误判为 `inconclusive`，尽管空字符串是它的子串。
- **`find_undeclarable`：**
  - 能找到顶层、`properties` 嵌套、`items` 下、`allOf` / `anyOf` / `oneOf` 各自之下、以及 `$defs` 下的不合规名字。
  - 能找到名为 `default`、`enum`、`const`、`properties` 的定义之下，以及 `patternProperties.default` 之下的不合规名字。这些正是 pi 漏掉的情况。
  - 不报告 `enum`、`const`、`default`、`examples` 的值，含 `properties` 的厂商扩展字段，定义名，以及 `patternProperties` 的键。
  - 布尔 schema 和非 dict 的 schema 正常处理，不报错。
  - 各类别分开报告；`other_char` 记下具体字符；能发现末尾换行（`"q\n"`）。
  - 单个属性名就叫 `filter.StartTime<` 时，路径里保持为一段。
- **快照：** 构造之后修改 SDK `Tool` 的 schema，`parameters` 和 `schema_findings` 都不变。在每条线路上构建并转换请求之后，快照保持不变。
- **异常隔离：** 525 层的 schema，以及被打桩成抛异常的 `find_undeclarable`，都让该工具以原 schema 注册、记为未检查、只记一条警告，同一服务器的其他工具照常注册。
- **注册：** 一个服务器带一个受影响的工具。阶段 B 中该工具照常注册和提供；`agentao.log` 只有一条单行警告，名字含换行时也是一行；`/mcp verbose` 显示转义后的路径和类别，长路径和长列表都按上限截断。
- **刷新：** 只有 `"refresh_tools": true` 的服务器才会重新检查。
- **阶段 C，使用测试注入的规则表：**
  - 受影响的键下请求里没有该工具；其他键照常提供，包括 `api_format` 相同但 `base_url` 不同的键。
  - `/provider` 或 `/model` 切换后，从下一次请求起改变提供的工具。
  - 精确调用被排除的工具会被拒绝，并保留原名。`mcp_demo_deploy` 可用、`mcp_demo_deploy_tool` 被排除时，调用 `mcp_demo_deploy_tool` 被拒绝，不会作为 `mcp_demo_deploy` 执行。写入历史（`normalize_tool_calls`）和 planner 两处都如此。
  - D7 的四个案例（省略前缀 `mcp_demo_`），写入历史（`normalize_tool_calls`）和 planner 两处都要验证：

    | 可用 | 被排除 | 调用 | 预期 |
    |---|---|---|---|
    | `deploy` | `deployTool` | `deploy_tool` | 拒绝，不作为 `deploy` 执行 |
    | `deploy_tool` | `deploy` | `deploy_tool` | 执行 `deploy_tool`（精确的可用名） |
    | `deploy_tool` | `deployTool` | `deploy_tool` | 执行 `deploy_tool`（精确的可用名） |
    | `deploy` | `Deploy_tool`、`DEPLOY_TOOL` | `deploy_tool` | 拒绝（对被排除名字的歧义匹配），不作为 `deploy` 执行 |
  - `spells_any` 遇到歧义键返回 `True`。提取共享辅助函数后，`repair_tool_name` 的现有测试原样通过。
  - "未找到"消息只列出提供的工具。
  - 使用父代理模型的子代理，请求里同样没有该工具。定义里指定了其他模型的子代理按自己的键判定：父模型拒绝而子模型接受时提供该工具，反之亦然。
- **签名推理块绑定：** 恢复逻辑本身已由 `tests/test_anthropic_thinking_block_binding.py` 覆盖。新测试覆盖 MCP 刷新对实际发送的 `tools` 数组的影响：

| 刷新前 | 刷新后 | 预期 |
|---|---|---|
| 可声明 | 不可声明 | 工具从请求中移除；工具定义摘要（`llm-cache-diagnostics.md` D1）随之变化；端点拒绝重放的推理块时，已有的恢复机制接手 |
| 不可声明 | 可声明 | 工具重新进入请求；同样两项检查 |
| 不可声明 | 仍不可声明 | 实际发送的 `tools` 数组和摘要都不变 |

## 8. 不做的事与待决问题

- **Q1. 按服务器的覆盖开关。** 例如在规则出错的端点上设置 `"schema_check": "report"`。按 D3，规则永远不会作用到没探测过的端点，所以只有当规则在它被证实的那个端点上本身就错了，才需要这个开关。
- **Q2. 严格函数调用。** `openai-responses` 以 `strict: false` 发送工具，严格模式有自己的 schema 规则。如果将来开启严格模式，再回头看。
- **Q3. 阶段 C 从哪里获得规则。已决定：静态规则表**，随 agentao 发布，按 D3 的键区分，只从 §6 的结果填入。
  - **选它的理由：** 证据可审计，不需要先失败一次请求，与重试路径没有耦合。
  - **代价：** 只覆盖维护者探测过的端点，模型更新后会过时。
  - **像工具图片那样的运行时闩锁（`_tool_image_latch`）推迟。** 它与 D11 冲突，因为工具列表会在一次请求失败之后改变。它还会在现有的图片错误恢复和工具 schema 错误识别（`runtime/chat_loop/_runner.py:1637–1652`，`_is_tool_schema_error`）之外，再加一种解读 400 的方式，这种交互需要单独设计。
- 不做：改写属性名（D1）、经 code mode 调用被排除的工具、检查属性名以外的 schema 特性。
