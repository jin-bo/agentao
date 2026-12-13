# 服务商可能拒绝的 MCP 工具 Schema

状态：实现中。阶段 A 和 B 已实现，尚未发布：B 在 `agentao/mcp/schema_compat.py`，A 在 `scripts/probe_tool_schema_compat.py`（首次线上运行已记录在 §6）。§5 第 5 版已完成三轮设计评审，实现它的探测脚本经过了四轮代码评审。第 2 次运行（§6）探测了全部十组，为一个键支撑五条只限顶层的规则，自阶段 C 第二步起生效。阶段 C 的设计（第 6 版，§9）已通过评审。第一步和第二步已实现：规则表（`agentao/mcp/schema_rules.py`）和 `McpTool.declarable()`，以及 D6 的请求过滤和 D7 的执行保护，每个模型响应共用一个可用性判定（`agentao/runtime/tool_availability.py`）。第三步 D8 的报告（`/mcp verbose`、日志、CLI 提示）也已实现。第五步的 `--sweep-other-char` 已实现（§5）；它的运行（§6 第 3 次运行）为 30 个字符各支撑一条只限顶层的规则，这个键共有 33 条规则。D3 的规范化 `base_url` 在 `agentao/llm/_base_url.py`，与 Messages 适配器共用。阶段 A 和 B 已通过设计评审。目标版本：0.5.26 交付阶段 A 和 B；阶段 C 有条件进入（§2）。借鉴自 pi-mono `3775f0fa2`（"declarability check"）。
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
- 规则的 `base_url` 按规范形式匹配：运行时的键是配置里的原始字符串，而同一个端点有好几种写法（D3）。

第 5 版第 2 轮（评审后修订）：
- 带用户信息、查询参数或片段的 `base_url` 没有规范形式，既不能支撑规则，也不匹配任何规则（D3）。原先先去掉查询参数，会把不同的请求目标合并成一个。
- 两种探测位置都被拒绝，只覆盖这两种结构，不再推出"任意位置"（§5）。
- 规则 3b 比较状态码、错误路径和名称约束，不比较全文，因为全文里带请求 ID（§5）。
- §7 消除了 `empty` 组与 3b 的冲突。

第 5 版第 3 轮（评审后修订）：
- 规范化最多去掉一个末尾的 `/`；路径里有空段的 URL 没有规范形式（D3）。
- 按 3a，若文本给出指向属性的结构化路径，两次的路径都必须是被测位置；按 3b，两次说明的名称约束必须相同（§5）。
- `empty` 组不再把凭据错误当成空属性名（§5"对代码的影响"）。

第 6 版（2026-12-13；三轮评审后通过）：§2 要求的阶段 C 复审，对照第 2 次运行得到的五条规则。复审记录在 §9，结论已并入决策表的 D2、D3、D6、D7、D8。第 2 轮（评审后修订）：R1 选方案 A，且不阻塞阶段 C；规则键用请求实际写的模型，宿主自行提供 `tools` 数组或目标无法确定时不排除任何工具（R2）；请求、历史规范化和规划器共用一个可用性判定（R4）；报告和过滤读同样的路径形状，`nested` 不等于"已证实"（R5）；排除集合变化时给一条 CLI 提示（R5）。第 3 轮（通过，附三处细节）：区分缺少 `model` 键和值不是字符串，`tools` 只要键存在就算（R2）；被排除的位置必须有 `rejected` 证据，`accepted` 只用于限定规则范围（R3）；一条发现命中就排除工具，刷新时被移除的工具不会被报告为恢复可用（R5）。

## 1. 问题

Agentao 把 MCP 工具的 `inputSchema` 原样发给模型：

- `mcp/tool.py:142–151` 返回服务器给的 schema，只在缺少时补上 `"type": "object"`。
- `tools/base.py:378–397`（`ToolRegistry.to_openai_format`）把所有已注册工具放进请求。
- 各线路适配器原样转发 `parameters`（Anthropic：`llm/_anthropic_messages.py:440–454`）。

pi-mono 记录过：只因为一个工具含有 `$vectorSearch`、`StartTime<` 这类参数名，Anthropic 就拒绝了**整个请求**，即使模型根本不打算调用这个工具。一个 MCP 服务器带了这样的 schema，会让会话里的每个请求都失败。

本地已验证的部分：用 Python MCP SDK 构造三个工具（`q`、顶层 `$vectorSearch`、嵌套 `filter.StartTime<`），它们都原样进入了 Anthropic 请求体。第 1 次探测（§6）已对线上 API 复现了**顶层**属性名的拒绝；同样的字符放到下一层则被接受。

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
| D2 | 每个类别、以及 `other_char` 中的每个字符，单独判定。`$` 被拒，不说明 `:` 或 `non_ascii` 会被拒 | 有的服务商接受非 ASCII 参数名。按比证据更宽的规则排除，会让本来能用的工具不可用。`$` 和 `<` 以外的字符，只能由可选的 `--sweep-other-char` 探测得出规则，绝不从拒绝报错引用的正则推出（§9 R1） |
| D3 | **线路选择不变；兼容性按端点区分**，键为 `(api_format, base_url, model)`。工具图片闩锁的键形状相同（`runtime/chat_loop/_runner.py:1824`，`_tool_image_latch_key`），但有意保留配置里的原始字符串：它是本进程从这一个确切配置学到的。**`model` 是请求实际写的模型**（§9 R2）：`extra_body` 没有 `model` 键时用 `llm.model`；有且是字符串时用 `extra_body["model"]`；否则（`None`、数字等）目标未知，不适用任何规则。`extra_body` 有 `tools` 键时（即使是 `tools=[]`），它会替换过滤后的数组，所以不排除任何工具，并在 `agentao.log` 记一次"宿主自行提供了工具定义"。子代理继承 `extra_body`，它的键同样适用。规则从不作用于未证实拒绝的键。以 `anthropic-messages` 访问、但没探测过的网关只报告。**规则按规范化的 `base_url` 匹配，而不是配置里的原始字符串。**只有不含用户信息、查询参数和片段的 URL 才有规范形式。规范化分两步：（1）对配置里的原始字符串做该线路自己的裁剪，与适配器完全一致（`anthropic-messages` 见 `llm/_anthropic_messages.py:571–586`：先去掉末尾的 `/`，再去掉末尾的 `/v1`），适配器和查表调用同一个函数；（2）协议和主机名转小写，去掉默认端口。如果此时路径里有空段（任意位置出现 `//`，包括末尾），该 URL 没有规范形式；否则去掉**一个**末尾的 `/`。带用户信息、查询参数或片段、或者无法解析的 `base_url` **没有**规范形式：不匹配任何规则，对它的探测也不能支撑规则，只报告。规则表存规范形式，运行时查表前也把 `llm.base_url` 按同样方式规范化 | `llm/CLAUDE.md` 禁止从 URL、服务商名或模型名推断**线路**，但不禁止按端点记录**已证实的能力**，图片闩锁就是这样做的。按线路定规则，会在接受这些工具或从没测过的网关上也排除它们。不能为了匹配而去掉查询参数：适配器在原始字符串上判断 `/v1`，所以 `…/v1?tenant=A` 不会被裁剪，SDK 发往的目标与 `…/v1?tenant=B`、`…/v1` 都不同。先去掉查询参数，一条规则就会覆盖没人探测过的端点。斜杠也是同类情况：SDK 会保留重复的斜杠，所以 `/gateway/` 和 `/gateway//`（Chat Completions），或 `/gateway/v1` 和 `/gateway///v1`（Messages，适配器会把后者裁剪成 `/gateway//`），请求的路径都不同。去掉所有末尾 `/` 会把它们合并 |
| D4 | 检查在注册工具的地方运行，即 `tooling/mcp_tools.py::_register_entries`，首次注册和刷新共用这一处。检查本身从不触发 `tools/list` | 只有声明了 `"refresh_tools": true` 的服务器才会被重新列出（`mcp-tool-list-changed.md` D1）。兼容性检查不能自己打开动态刷新 |
| D5 | 阶段 B 在两处报告，都把属性名当作不可信文本。**`agentao.log`**：注册时每个受影响的工具一条警告，控制字符转义，保证一条警告只占一行。**`/mcp verbose`**：每个受影响的工具一行，经过现有的 `cli/commands/mcp_verbose.py::_clean`，它已经去掉终端控制字符并调用了 `rich.markup.escape`，不要再转义一次。两处都把路径截到 120 个字符、每个工具最多列 5 条，并注明省略了几条。每条发现都注明位置（`schema_compat.placement`）：**top level**（直接位于根的 `properties`）、**nested**（只经过对象 `properties` 链）或 **elsewhere**（`$defs`、`items`、组合关键字等）；顶层的发现排在前面。有顶层发现的工具，给出"它的 schema 可能让请求失败"的警告；发现都在顶层以下的工具，给出较轻的提示：目前唯一探测过的 API 只拒绝顶层名字（§6），其他位置未经测试。启动时不往控制台打印 | 这些名字是服务器公开的，但仍可能含换行、终端控制序列、Rich 标记或超长字符串。对 `_clean` 的输出再 `escape` 一次，会把反斜杠显示出来。只报告的阶段不应给每个会话添噪音 |
| D6 | 阶段 C：规则放在 `agentao/mcp/schema_rules.py`（只依赖标准库），每条是不可变的 `(api_format, base_url, model, category, chars, scope, evidence)`，`scope` 为 `top_level` 或 `two_structures`。只要有一条发现匹配 `key` 下的规则，`McpTool.declarable(key) -> bool` 就是 `False`：类别相同，`other_char` 有共同字符，路径符合规则的形状（§9 R3）；`too_deep` 从不匹配，检查失败的工具仍可提供。`ToolRegistry.to_openai_format` 新增 `key=None`；`None` 不排除任何工具，直接调用它的宿主看不到变化。仓库内每个调用方都显式传键（`_runner.py:471`、`_runner.py:559`、`agent.py:2000`），有测试在调用点没传时失败。另一个测试解析每条规则指向的 §6 那一行：键、类别和字符相同；每个被排除的位置都有 `rejected` 证据；`accepted` 只用于限定规则；任一位置为 `inconclusive` 时不建规则 | 一个判定函数，只在构建请求工具列表的那一处读取。`/provider` 或 `/model` 切换会改变键，下一次请求即生效 |
| D7 | 阶段 C：**精确命中可用工具名时一律接受；拼出任一被排除工具的名字（包括歧义匹配）一律拒绝；不会越过被排除工具修复到可用工具上。** `ToolRunner.normalize_tool_calls`（`runtime/tool_runner.py:226–247`，写入历史前）和 planner（`runtime/tool_planning.py:577–592`）共用以下顺序：（1）清洗模型返回的名字。（2）若它精确命中一个已注册工具：该工具在当前键下可用就直接采用，被排除就拒绝。（3）否则，若 `spells_any(name, excluded_names)` 为真，拒绝。（4）否则，只针对可用工具，照现有方式用 `repair_tool_name` 修复。被拒绝的调用保留原名，返回的结果写明该工具在本端点不提供。**一个可用性判定**（§9 R4）：请求、历史规范化和 planner 都向同一个函数询问 `(tool, key)`；每个模型响应只算一次，同一个响应的规范化和执行使用相同的键和排除集合。被排除的工具留在注册表里，所以换一个键会重新提供它，子代理也按自己的键判定。plan mode、`enabled_tools` 和权限引擎的语义不变；排除在它们之前判定，表现为"未提供"，绝不表现为拒绝。有一个测试走完整条路径：历史保留原名、planner 拒绝、不询问权限引擎、MCP 服务器收不到调用。`ToolRegistry.get` 的"未找到"消息（`tools/base.py:357–368`）只列当前键下提供的工具。`spells_any` 是 `runtime/name_repair.py` 里的新函数，与 `repair_tool_name` 共用候选生成：被问名字的各级拼写，以及目标名字的变体索引，都提取到同一个辅助函数里，两者不会走样。只要有**任何**命中就返回 `True`，包括两个目标名字共用同一个键的情况。`repair_tool_name` 行为不变，由现有测试固定 | 每一步都对应一个已验证的案例（省略公共前缀 `mcp_demo_`）。第 2 步放在最前，是因为精确的可用工具名必须能用：`deploy_tool` 可用、`deploy` 或 `deployTool` 被排除时，调用 `deploy_tool` 正是请求里提供的工具，但拿被排除的名字去修复，会把它读成 `deploy` / `deployTool`。第 3 步不能用 `repair_tool_name(...) is not None`，因为 `None` 既表示"没有匹配"，也表示"有歧义"：`Deploy_tool` 和 `DEPLOY_TOOL` 都被排除时，它对 `deploy_tool` 返回 `None`，接着针对可用的 `deploy` 修复，就会执行 `deploy`。只检查修复*结果*也不够：`deploy` 可用、`deployTool` 被排除时，去后缀（`runtime/name_repair.py:144–166`）的优先级高于反向规范化（`:169–190`），不论拿完整注册表还是只拿可用工具，`repair_tool_name("deploy_tool", …)` 都返回 `deploy`。第 3 步按失败即拒绝处理：一个本来也可能指可用工具的拼写会被拒绝，模型随后可以用精确名字调用那个工具，第 2 步会接受它 |
| D8 | 被排除的工具在该端点上**完全不可用**。`/mcp verbose` 和 `agentao.log` 的警告用这几个字直说。每条发现单独判定，一条发现命中规则就排除整个工具。在有规则的键上，按与过滤相同的路径形状，发现报告为已证实拒绝、已证实接受或未验证；阶段 B 的 `nested` 标签绝不等于接受（§9 R5）。`/mcp verbose` 把被排除的工具列为 **Not offered on this endpoint**，注明规则类别和 §6 的日期。`agentao.log` 在注册时每个被排除的工具一行，键变化改变排除集合时再记一行。CLI 只在该集合变化时打印简短提示（`MCP: N tools unavailable on this endpoint. Run /mcp verbose for details.` / `MCP: N tools are available again.`）；只有仍然注册着的工具才算恢复可用，刷新时被移除的工具不会被提示 | pi 还能从 code mode 调用这类工具；Agentao 没有 code mode，这不是降级，是工具没了 |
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

**字符扫描**（`--sweep-other-char`，§9 R1）用另一批组代替上面十组：`[A-Za-z0-9_.-]` 以外的每个可打印 ASCII 字符，共 30 个，每个测两种位置，60 组。测试名是 `probeXname`，只替换 `X`；对照名是同样长度的 `probe_name`；结构与上表相同。判定规则不变。它的结果表每个字符一行：`| Date | Endpoint | api_format | Model | Character | top | nested |`（中文版表头为 `| 日期 | 端点 | api_format | 模型 | 字符 | 顶层 | 嵌套 |`），*Character* 一列写码点和字符（`U+003A :`、`U+0020 (space)`、`U+007C \|`）。证据测试只读码点，不读字形，并把每一行当作该字符的两列。同一天、同一个键上的字符扫描和类别探测，对 `$` 和 `<` 的结果必须一致，否则两者都不能支撑规则。

**每组的结果。** 按以下顺序判定，先满足的规则生效：

1. **`inconclusive`：** 对照失败，或任一请求遇到 429、5xx、超时、网络错误，或者错误**没有**点名被测属性、且读来是限流、额度、计费、凭据或模型不存在的错误。后几类按具体短语匹配，不按单个词匹配，因为 schema 拒绝也可能出现"not supported""permission"之类的词。点名了被测属性的 400 / 422 一律视为与 schema 有关，不论其他措辞。
2. **`accepted`：** 对照和测试请求都成功。
3. **`rejected`：** 对照成功，测试请求两次都以同一个状态码（400 或 422）失败，且两次的错误文本满足 a、b 中的**同一条**，证据也相同。按 3a，两次都点名被测属性；若文本给出指向该属性、或指向容纳它的 `properties` 映射的结构化路径，该路径必须是被测位置（顶层组为 `…properties.<name>`，前面不再有别的 `properties` 段；嵌套组为 `…properties.filter.properties.<name>`），且两次相同。只点名属性、不带路径的文本仍然算数，但必须**有上下文**：名字带引号，或紧跟在 "property"、"field"、"key"、"parameter"、"argument" 之后，或跟在 `properties.` 之后。先去掉 URL，规则 1 的豁免也用同一套判断，所以 `查询模型失败` 不算点名 `查询`，链接里的名字也不算点名。

   **证据从哪里读。** 路径从错误正文的 `message` 和 `param` 里分字段读取，再合并：两处给出的相同路径只算一次；只要出现被测映射、或经过被测属性的路径**以外**的任何路径，这次尝试对 3a 和 3b 都作废。不带 schema 根的路径同样算数：从 `properties` 开始的，按从 schema 根开始读取，和其他路径一样检查位置；从别处开始的，位置无法确定，这次尝试作废。明确给出的工具索引必须是 `0`，因为探测只发一个工具。只读这些形式；不够确定的一律判 `inconclusive`。路径在专为找路径而规范化的副本里查找；约束从原始的 `message` 里读。按 3b，两次给出同一条 `properties` 路径（规范化为点分段后比较，如 `tools.0.custom.input_schema.properties`），且说明了**相同的**名称约束：错误正文里完整的 `message`，完全按服务端写的原样比较，空白、引号内的内容和大小写都保留（它不含请求 ID；没有正文时，用完整的错误文本）。无法完整读出的约束（以 `:` 结尾、引号没闭合、或 "pattern" 后面没有引用的内容）判为 `inconclusive`。**文本的其余部分不比较：**两次相同的拒绝，请求 ID 不同，时间戳或追踪 ID 也可能不同。
   - **a. 点名了被测属性**或它的 JSON 路径。`empty` 组的属性名是空字符串，用子串判断会在任何文本里"找到"它。该组只认明确说明属性名为空的错误，或末段为空的结构化错误路径。
   - **b. 指向被测那一层的属性名约束。** 两次文本都 (i) 给出**被测深度**上 `properties` 映射的错误路径：顶层组要求路径以 `input_schema.properties`（或该线路的等价写法，如 `parameters.properties`）结尾，后面不再有 `properties` 段；嵌套组要求路径继续进入 `properties.filter.properties`。并且 (ii) 说明了对属性**名或键**的约束：出现 "property key(s)" 或 "property name(s)"，并伴有 "pattern"、"match" 或 "must"。单独引用的正则不算数，因为没有东西把它和属性名联系起来（"Model ID must match '^[A-Z]+$'"）。单元格显示 `rejected (constraint)`，便于和 3a 区分。
4. **`inconclusive`：** 其余所有情况，包括既没点名被测属性、也没指向被测那一层名称约束的 schema 类错误。

为什么规则 3b 的证据足够：对照和测试只差一个属性名，别的完全相同。对照成功，测试两次失败，状态码、错误路径和名称约束都相同。文本把错误定位到恰好那一层的 `properties` 映射，并说明是名称约束。端点不复述出错的名字，是报告不完整，不是原因不明。规则 3b 仍然拒绝两种更弱的情况：错误指向别的层级，以及只说"invalid tool schema"、没有说明名称约束的笼统错误。这两种都仍是 `inconclusive`。

脚本输出一张 Markdown 表，直接贴进 §6。表中记录日期、SDK 版本，拒绝时还记录状态码和错误信息的前 200 个字符。报告里端点只显示协议和主机名，去掉用户信息、路径和查询参数，因为兼容网关可能在其中带凭据或租户信息。配置里的 `base_url` 从不打印。唯一的例外是 `--show-base-url`：它打印规范形式（D3），不含用户信息、查询参数和片段，而且只对有规范形式的 `base_url` 打印。错误文本依次经过四步：（1）文本里的每个 URL 都缩减为协议和主机名，与端点列相同，因为网关可能回显完整的 `base_url`，而 `security/secret_scan.py::redact` 只匹配已知的凭据格式，识别不了任意的用户信息、路径和查询参数；（2）`redact`；（3）去掉控制字符；（4）为表格单元格转义 `|`。

**采纳规则。** 只有 `rejected`（无论按 3a 还是 3b）能支撑一条规则。规则的范围严格等于证据覆盖的范围：

- 探测时的键 `(api_format, base_url, model)`（D3）；
- 测过的类别；对 `other_char` 只覆盖测过的那个字符（D2）；
- **位置，按每个类别自己的一对结果决定：**

| 顶层 | 嵌套 | 规则 |
|---|---|---|
| rejected | rejected | **探测过的两种结构** |
| rejected | accepted | **只限顶层** |
| accepted | rejected | 无（只报告）：没有证据说明这种端点如何遍历 schema |
| 任一为 `inconclusive` | | 无（只报告） |

  规则只针对该类别中 `Finding.path` 形状探测过的发现排除工具。**只限顶层：**`("properties", name)`。**探测过的两种结构：**前者，或 `("properties", <对象属性>, "properties", name)`。其他位置无论哪种规则都只报告：更深的 `properties` 链、`$defs`、`items`、组合关键字、根级 `$ref`。两次拒绝不能说明端点处处都检查：它可能递归检查 `properties`，却跳过未引用的 `$defs` 或 `items` 里的 schema，这时本检查就会排除一个其实能用的工具。别的结构要等有探测组覆盖后才算在内（Q4）。

规则条目必须指向 §6 里的一行结果。结果行可以先单独合入；采纳规则的 PR 再引用这行已合入的结果。

**对代码的影响。** 都已完成，只有阶段 B 那一项里与端点相关的一半移到阶段 C：
- `scripts/probe_tool_schema_compat.py`（已完成）：收紧了 `empty` 组。第 4 版脚本会把 `Invalid API key: empty value` 和 `API key must not be empty` 判为 `rejected`：`_EMPTY_NAME` 把 "empty" 附近单独出现的 "key" 当成空属性名，这一命中又触发了规则 1 对"点名属性的错误"的豁免，于是凭据短语根本没被检查。现在空名称的说法必须带 "property"（"property name"、"property key"），且 `empty` 组不适用规则 1 的这项豁免；末段为空的路径仍然算数。规则 3 从错误正文自己的 `message` 和 `param` 里读路径，而不是从正文的 `repr` 里读，所以 `repr` 加上的引号改变不了路径；找路径之前先去掉 URL。另外：再加三个嵌套组（共十组），`classify` 加规则 3b，新增 `rejected (constraint)` 单元格，表头改为每组一列。新增 `--show-base-url` 开关：打印规范化的 `base_url`（D3）而不是只打印主机名，用于要支撑规则的那次运行。对没有规范形式的 `base_url`，只打印主机名，并把该行标为不能支撑规则。默认关闭，因为路径里可能带租户信息；只有端点路径不涉密时，维护者才打开它。§6 里支撑规则的结果行必须来自这样的运行。
- 阶段 B 的报告：说明每条发现位于哪一层（**已完成**，见 D5）。至于说明*当前*端点是否已知会接受某个名字，需要已证实规则的表和按当前键查表；这两样都属于阶段 C，表由阶段 C 引入，所以这一半在阶段 C 实现。在那之前，报告对发现都在顶层以下的工具只给较轻的提示，依据是 §6。

## 6. 结果

脚本输出的表格。`tests/test_probe_tool_schema_compat.py` 把它的表头钉在英文版第一行 `| Date |` 上，所以它一直放在 §6 最前面。它按第 5 版每组一列。

| 日期 | 端点 | api_format | 模型 | `$` 顶层 | `$` 嵌套 | `<` 顶层 | `<` 嵌套 | non_ascii 顶层 | non_ascii 嵌套 | too_long 顶层 | too_long 嵌套 | empty 顶层 | empty 嵌套 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|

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

**第 1 次运行指向的规则。** 第 1 次运行提示 `$` 和 `<` 可以定"只限顶层"的规则；另外三个类别没有探测嵌套配对，什么也说明不了。那次配置的 `base_url` 是 `https://api.anthropic.com/v1`，规范形式（D3）就是主机名本身；第 2 次运行确认了这个键。

**第 2 次运行，2026-12-13。** `--provider CLAUDE --show-base-url`，全部十组，25 个请求（十个对照、十个测试，五个被拒的组各重发一次）。使用第 5 版脚本。agentao 0.5.25.dev0，openai 2.24.0，anthropic 1.7.0。配置的 `base_url` 仍是 `https://api.anthropic.com/v1`，端点列是它的规范形式。

| 日期 | 端点 | api_format | 模型 | `$` 顶层 | `$` 嵌套 | `<` 顶层 | `<` 嵌套 | non_ascii 顶层 | non_ascii 嵌套 | too_long 顶层 | too_long 嵌套 | empty 顶层 | empty 嵌套 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | rejected (constraint) | accepted | rejected (constraint) | accepted | rejected (constraint) | accepted | rejected (constraint) | accepted | rejected (constraint) | accepted |

所有拒绝的报错与第 1 次运行相同，每组两次，两次之间只有请求 ID 不同：

```text
400 invalid_request_error: tools.0.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}$'
```

第 2 次运行说明：
- **五类被测属性名在顶层均被拒绝，在 `properties.filter.properties` 均被接受。** 其他嵌套结构（更深的 `properties` 链、`$defs`、`items`、组合关键字、根级 `$ref`）尚未验证（Q4）。
- **两次运行都探测过的七组，结果一致。**

**第 2 次运行支撑的规则**，按 §5 的位置表（顶层拒绝、嵌套接受：**只限顶层**）。键为 `(anthropic-messages, https://api.anthropic.com, claude-sonnet-5-5)`。

| 类别 | 规则 |
|---|---|
| `other_char` `$` | 只限顶层 |
| `other_char` `<` | 只限顶层 |
| `non_ascii` | 只限顶层 |
| `too_long` | 只限顶层 |
| `empty` | 只限顶层 |

`other_char` 只覆盖探测过的这两个字符（D2）。按第 2 次运行，名字里含有其他规则外 ASCII 字符（如 `:` 或空格）的工具，在这个键上只报告；这些字符由下面的第 3 次运行探测。

已证实规则：上面五条，只适用于这一个键。自阶段 C 第二步起生效：规则条目在 `agentao/mcp/schema_rules.py`，每条都指向这一行结果，`tests/test_mcp_schema_rules.py` 逐条对照检查。

**第 3 次运行，2026-12-13。** `--provider CLAUDE --show-base-url --sweep-other-char`，全部 60 组，150 个请求（60 个对照、60 个测试、30 次拒绝各重发一次）。agentao 0.5.25.dev0、openai 2.24.0、anthropic 1.7.0。配置的 `base_url` 仍是 `https://api.anthropic.com/v1`，端点一列是它的规范形式。

| 日期 | 端点 | api_format | 模型 | 字符 | 顶层 | 嵌套 |
|---|---|---|---|---|---|---|
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0020 (space) | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0021 ! | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0022 " | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0023 # | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0024 $ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0025 % | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0026 & | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0027 ' | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0028 ( | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0029 ) | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002A * | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002B + | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002C , | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002F / | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003A : | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003B ; | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003C < | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003D = | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003E > | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003F ? | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0040 @ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005B [ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005C \ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005D ] | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005E ^ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0060 ` | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007B { | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007C \| | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007D } | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007E ~ | rejected (constraint) | accepted |

每次拒绝都是第 2 次运行的那条报错，每组两次，只有 request id 不同：

```text
400 invalid_request_error: tools.0.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}$'
```

第 3 次运行说明：
- **`[A-Za-z0-9_.-]` 以外的每个可打印 ASCII 字符，在顶层都被拒绝，在 `properties.filter.properties` 都被接受**（同样包在 `probeXname` 里）。拒绝报错引用的正则，现在对每个字符都有了单独的证据，符合 D2。
- **`$` 和 `<` 的结果与第 2 次运行一致**（测试名不同，结论相同），两行结果一致，都支撑这两条规则。

**第 3 次运行支撑的规则：** 30 个字符各一条 `other_char` **只限顶层**规则，键相同。加上第 2 次运行的五条，这个键共有 33 条规则：每个字符一条，另有 `non_ascii`、`too_long`、`empty`。这个键拒绝的顶层名字现在都会被排除；往下一层的名字仍然提供，其他嵌套位置仍未验证（Q4）。

## 7. 测试

- **探测脚本（离线）：**
  - 不带 `--yes` 时不发任何请求（用一个任何调用都会失败的 transport 验证）。
  - §5 判定顺序的每一条都判得对，包括重叠情况：对照失败而测试成功（`inconclusive`），以及两次 429、错误文本提到 `parameters`（`inconclusive`）。
  - 报告里的端点去掉了用户信息、路径和查询参数；错误文本里的 `|` 和控制字符已转义。加 `--show-base-url` 时打印规范形式（D3）；带用户信息、查询参数或片段的 `base_url` 只打印主机名，并标为不能支撑规则。
  - 规则 3b：第 1 次运行中 Anthropic 的报错文本，对顶层组判为 `rejected (constraint)`，对嵌套组判为 `inconclusive`（它的路径停在顶层映射）；指向正确层级、但没有说明名称约束的文本（"invalid tool schema"）判为 `inconclusive`；点名了属性的文本仍按 3a 判为 `rejected`。
  - §5 的位置表：四行各自得出文档规定的规则。
  - 两次拒绝状态码、路径和约束相同、只有请求 ID 不同，判为 `rejected`（3a、3b 都一样）；`properties` 路径不同则判为 `inconclusive`。
  - 带结构化路径的 3a：先 `input_schema.properties.$vectorSearch: invalid key`、再 `input_schema.properties.filter.properties.$vectorSearch: invalid key`，判为 `inconclusive`（路径不同）；后者出现两次时，对顶层 `$` 组判 `inconclusive`（位置不对），对嵌套组判 `rejected`。
  - 3b 两次路径相同、但约束不同，判为 `inconclusive`。
  - `empty` 组：`Invalid API key: empty value` 和 `API key must not be empty` 判为 `inconclusive`（凭据错误），不是 `rejected`；`Property names must be non-empty` 仍判 `rejected`。
  - 回显了完整 `base_url`（用户信息、租户路径、查询参数）的错误文本，输出里只剩协议和主机名。
  - `empty` 组里既没有说明属性名为空、也不满足 3b 的错误判为 `inconclusive`，尽管空字符串是它的子串。第 1 次运行的报错满足 3b，对顶层 `empty` 组判为 `rejected (constraint)`，对嵌套 `empty` 组判为 `inconclusive`。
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
  - 规范化的 `base_url`（D3）：有一条针对 `https://api.anthropic.com` 的规则时，在 `anthropic-messages` 上配置 `https://API.anthropic.com:443/v1/` 能匹配；在 `openai-completions` 上配置 `https://api.anthropic.com/v1` 不匹配（该线路保留路径）。`…/v1?tenant=A`、`https://user:pw@api.anthropic.com` 和带片段的 URL 不匹配任何规则；Chat Completions 上 `/gateway/` 与 `/gateway` 共用一个键，`/gateway//` 没有键；Messages 上 `/gateway/v1` 得到 `/gateway`，`/gateway///v1` 没有键；规范化函数与适配器的裁剪在所有用例上一致（同一个函数）。
  - **只限顶层**的规则会排除坏名字直接位于 `properties` 下的工具；坏名字只在 `properties.filter.properties`、`$defs`、`items` 或根级 `allOf` 下的工具照常提供。
  - **两种结构**的规则还会排除 `properties.filter.properties.<name>`；坏名字只在第三层 `properties`、`$defs`、`items` 或根级 `allOf` 下的工具仍照常提供。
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
- **Q4. 探测尚未覆盖的结构。** 探测覆盖两种结构：直接位于 `properties` 的名字，和对象属性的 `properties` 里的名字。第 1 次运行说明 Anthropic 检查前者、接受后者。还没有运行能说明以下位置的坏名字会怎样：更深的 `properties` 链、`$defs`、`items`、根级 `allOf` / `anyOf` / `oneOf` 分支、根级 `$ref`。任何规则对这类工具都照常提供、只报告，也就是今天的行为：如果端点确实检查那里，请求会和现在一样失败。每种结构加一个探测组就能确定。
- 不做：改写属性名（D1）、经 code mode 调用被排除的工具、检查属性名以外的 schema 特性。

## 9. 阶段 C 复审（第 6 版）

按 §2，阶段 C 要等拒绝得到证实、**并且**对照证据重新评审 D3、D6、D7 之后才能开始。第 2 次运行（§6）证实了五条规则。本节就是这次复审，对照的是 `main` 的 `349283a3`。第 2 轮记录了评审对三个问题的回答（§9.4），并处理了第 1 轮的发现。第 3 轮通过了设计，附带的三处细节已并入下文；各项决定也已写入 D2、D3、D6、D7、D8。

### 9.1 为什么仍然需要阶段 C

在键 `(anthropic-messages, https://api.anthropic.com, claude-sonnet-5-5)` 上，只要有一个 MCP 工具在顶层带 `$vectorSearch`，会话里的**每一次**请求都会以 400 失败。目前没有任何恢复：`_is_tool_schema_error`（`llm/_retry.py:336`）只用来防止图片回退把这种 400 误读（`runtime/chat_loop/_runner.py:1646`）。阶段 B 的警告会点出这个工具，但用户仍得手动移除那个服务器。

### 9.2 证据覆盖的范围

一个键、五条规则，全部**只限顶层**。`other_char` 只覆盖 `$` 和 `<`（D2）。拒绝报错原样引用了端点自己的正则 `^[a-zA-Z0-9_.-]{1,64}$`，暗示正则以外的字符都会被拒；按 D2，这只是推断，不是证据。顶层带 `:` 或空格的工具仍可能导致请求失败。由于这些字符尚未探测，阶段 C 暂时不会排除它们。*（此后：第 3 次运行（§6）探测了全部 30 个字符，每个字符都支撑一条只限顶层的规则。）*

### 9.3 决定

**R1. 字符覆盖范围：方案 A，不阻塞阶段 C。** D2 不变：每个字符都需要自己的证据。现有五条规则足够作为阶段 C 的第一批规则。可选的 `--sweep-other-char` 单独实现、单独运行：规则字符集以外的每个可打印 ASCII 字符（空格和 `` !"#$%&'()*+,/:;<=>?@[\]^`{\|}~ ``，共 30 个），每个测两种位置，60 组，120–180 个请求（对照、测试，被拒时再重发一次）。测试名用固定的前后缀包住被测字符，即 `probeXname`，只替换 `X`，这样名字两端没有裸标点，报错文本不会因此产生歧义。方案 B（采纳拒绝报错里引用的正则）不采用：它相信的是关于没人发过的名字的报错文本。

**R2. D3：键是请求实际的目标。** 查规则用 `(api_format, canonical_base_url(api_format, llm.base_url), model)`，其中 `model` 是请求实际写的模型：
- `LLMClient.extra_body` 以后写覆盖的方式合并进请求体（`llm/client.py::_warn_structural_overlap`），所以宿主可以在那里写另一个模型。实际生效的模型取决于键是否存在，而不只看值：

  | `extra_body` | 生效模型 |
  |---|---|
  | 不含 `model` 键 | `llm.model` |
  | `model` 存在且为字符串 | `extra_body["model"]` |
  | `model` 存在但不是字符串（`None`、数字等） | 未知：不适用任何规则 |

  SDK 会把 `None` 和数字原样发出，所以存在但不是字符串的值，与缺少这个键不是一回事。
- `extra_body` 只要有 `tools` 键，不论值是什么（包括 `tools=[]`），都会整体替换过滤后的 `tools` 数组。这时阶段 C 对提供了哪些工具不作任何保证：不排除任何工具，并在 `agentao.log` 里记一次"宿主自行提供了工具定义"。
- 子代理继承父代理的 `extra_body`（`agents/tools/_wrapper.py:713–742`），以上两条同样适用于它的键。
- 没有规范形式的 `base_url`，或任何无法确定的目标，都不匹配规则，只报告。

模型按字符串精确比较，所以带日期的 ID 或别名在探测之前都不匹配（Q3 说的"会过时"的代价，失败方向是回到今天的行为）。`_tool_image_latch_key` 有意保留配置里的原始字符串：它是本进程从这一个确切配置学到的闩锁。两个键本来就该不同。

**R3. D6：规则表、判定和调用方。**
- **规则表：**`agentao/mcp/schema_rules.py`，只依赖标准库，一个由不可变条目组成的元组 `(api_format, base_url, model, category, chars, scope, evidence)`。`scope` 是 `top_level` 或 `two_structures`（§5）。`evidence` 指向 §6 的某一行。
- **规则表的测试要读证据内容。** 它解析条目所指的 §6 那一行，检查：该行的端点、`api_format` 和模型与条目的键相同；该行有条目类别的列，`other_char` 还要有那个具体字符的列；`scope` 能由该列的两种位置按 §5 的表推出（`top_level` 要求顶层 `rejected`、嵌套 `accepted`；`two_structures` 要求两者都 `rejected`）；条目排除的每个位置都有 `rejected` 证据。`accepted` 只用于限定规则范围，从不支撑排除。配对的任一位置为 `inconclusive` 时，不建立规则。
- **判定：**只要有一条发现匹配 `key` 下的某个条目，`McpTool.declarable(key)` 就是 `False`：类别相同；对 `other_char`，发现的字符里有条目的某个字符；路径符合条目的形状，`top_level` 是 `("properties", name)`，`two_structures` 是前者或 `("properties", x, "properties", name)`。`too_deep` 发现从不匹配。检查失败的工具仍可提供（§3）。
- **调用方：**`ToolRegistry.to_openai_format(plan_mode=, key=None)`。`key=None` 不排除任何工具，所以直接调用它的宿主看不到变化。仓库内的每个调用方都要显式传入算好的键（R2）：`runtime/chat_loop/_runner.py:471`、`:559` 和 `agent.py:2000`。有一个测试列出仓库内的调用点，发现有调用点没传 `key=` 就失败，免得以后新增的调用点无意中绕过过滤。

**R4. D7，以及所有路径共用一个可用性判定。** D7 的名字解析顺序不变（§4）。第 1 轮漏掉的是：目前决定模型能用什么的三条路径，读的是三样不同的东西。

| 路径 | 目前读取 |
|---|---|
| 发送的 `tools` 数组 | `ToolRegistry.to_openai_format()` |
| 进入历史前的名字修复（`ToolRunner.normalize_tool_calls`，`runtime/tool_runner.py:226–247`） | `self._tools.tools` |
| 规划器的查找和修复（`runtime/tool_planning.py:577–591`） | `self._tools.get()`、`self._tools.tools` |

`ToolRunner` 构造时不带键（`agent.py:963`）。如果只改 D6 的调用点，工具虽然从请求里消失了，对它的调用（来自历史，或记得它的模型）仍会经完整注册表执行。所以：
- **一个判定。** 请求、历史规范化和规划器都向同一个可用性函数询问 `(tool, key)`。每个模型响应只计算一次；同一个响应的规范化和执行，使用相同的键和相同的排除集合。
- **不从注册表里删除。** 被排除的工具仍然注册着，所以切换回别的模型时会重新提供它，子代理也按自己的键判定（D10）。
- **其他关卡的语义不变。** plan mode、宿主白名单（`enabled_tools`）和权限引擎都不变；排除在它们之前判定，表现为"未提供"，绝不表现为权限拒绝。
- **一个完整路径的测试。** 模型调用一个被排除的工具：历史保留它写的名字；规划器按 D7 拒绝，结果是"该端点不提供此工具"；不询问权限引擎；MCP 服务器收不到调用。§7 里 D7 的单元测试保留。

**R5. D8 和报告：两者用同一种路径解读。** 报告和过滤读同样的路径形状（R3）。`schema_compat.placement` 仍只是阶段 B 的标签；`nested` 覆盖所有对象 `properties` 链，而第 2 次运行只验证了其中一种形状，所以不能把 `nested` 读成"已知会被接受"。在有规则的键上：

| 发现 | 报告为 | 工具 |
|---|---|---|
| 顶层 `$vectorSearch` | 该端点拒绝（已证实） | 不提供 |
| `filter.$vectorSearch`（`properties.filter.properties`） | 该端点接受（已证实） | 提供 |
| `filter.range.$vectorSearch`（更深的链） | 未验证 | 提供 |
| `$defs`、`items`、`allOf` 或其他组合关键字下的名字 | 未验证 | 提供 |
| 顶层的 `:` 或空格 | 该端点拒绝（第 3 次运行证实；只有第 2 次运行的规则时为未验证） | 不提供 |
| 顶层的制表符 `\t`（没有运行探测过控制字符） | 未验证 | 提供 |

每条发现单独判定。一个工具的发现分布在多个位置时，只要有一条命中排除规则就排除整个工具，不管其他发现如何；报告仍逐条列出每条发现各自的状态。

没有规则的键、目标无法确定（R2）、或宿主自行提供 `tools` 数组时，报告保持阶段 B 的样子。报告出现在：
- **`/mcp verbose`**：按上表的说法列出每个工具的发现，被排除的工具列为 **Not offered on this endpoint**，注明规则的类别和 §6 那行结果的日期。
- **`agentao.log`**：注册时每个被排除的工具一行；键变化改变了排除集合时，再记一行，写明哪些工具被移出、哪些恢复。
- **CLI**：**只在排除集合变化时**打印一条简短提示，不在每轮重复：工具被移出时 `MCP: 2 tools unavailable on this endpoint. Run /mcp verbose for details.`，恢复时 `MCP: 2 tools are available again.`。只有原先被排除、**仍然注册着**、现在可以提供的工具才算恢复。`refresh_mcp_tools`（`tooling/mcp_tools.py`）会注销服务器移除的工具，单纯对比前后排除集合的差集，会把这样的工具提示为恢复可用；被移除的工具两种提示都不给。嵌入式宿主和 ACP 走各自的输出机制，这条提示只属于 CLI。

**R6. D11：不变。** 排除只在注册、刷新和键变化时改变 `tools` 数组，而这三处本来就会改变它。

**R7. 第一版不做覆盖开关（Q1）。** 规则只作用于它被证实的那个确切的键；规则错了，就发一个版本，同时修正 §6 和规则表。不做运行时闩锁（Q3）。

### 9.4 评审对第 1 轮问题的回答

| 问题 | 回答 |
|---|---|
| R1：方案 A 还是 B | **A**，且不阻塞阶段 C（R1）。 |
| R3：`key=None` 不排除任何工具 | **同意**，前提是仓库内每个调用方都显式传键（R3）。 |
| R5：只记日志够不够 | **不够**：排除集合变化时给一条简短的 CLI 提示（R5）。 |

第 3 轮：通过，附带三处细节，已并入正文：缺少与无效的 `model` 两种情况以及存在的 `tools` 键（R2）、`accepted` 的证据规则（R3）、混合发现与刷新（R5）。

### 9.5 实施顺序

1. ~~本修订：R2 的实际生效键、R4 的共用可用性判定、R5 的报告表。~~ 已完成（已通过评审，并入 §4）。
2. 规则表和 `declarable()`，连同读证据内容的测试。
3. **同一个功能 PR** 里同时做 D6 的过滤和 D7 的执行保护，不让任何一半单独上线。
4. CLI 提示和日志（R5）。
5. 单独做：`--sweep-other-char`、运行它、以及它支撑的规则。已完成：第 3 次运行（§6），30 条规则。
