---
status: proposal
---

# 工具选择准确率评测：工具越多，模型是否越容易选错？

**状态：** 提案，第 3 版（2026-12-14，经两轮评审）。M1 的离线模块已实现（§3.10）；运行器、归因和
统计尚未实现。来自 pi-mono 2026-12-13 的更新
分析（pi `7bfd08bd2`，`packages/evals/evals/codemode-tools.eval.ts`）。对照件：
[tool-selection-eval.md](tool-selection-eval.md)。第 2 版修正了期望答案（第 1 版用 Python
整数移植 pi 的生成器，得到了另一份数据），在名称修复之前记录模型的选择，去掉一个重名工具，
堵住 MCP 和内置工具的泄漏，并把归因拆成三个维度。第 3 版记录 M1 的实现：11 个内置工具、恰好
20 / 50 / 90 的档位、干扰池的顺序。各项修改列在 §7。

## 1. 为什么做

[tool-search](tool-search.zh.md) 要等三个触发条件之一。2026-10-03 的测量回答了工具定义
**花多少**（92 个工具，17,838 Token），但第 2 条仍空着：「经验观察到选择准确率回归（eval
证据：错误工具选择率随工具数上升）」。没人测过，所以决策只依据成本。

工具列表大时答错，有两种原因，修法不同：

- **选择错误**：工具太多，模型找错了工具，或一个都没调。只有这一种支持做 `tool_search`。
- **契约错误**：找对了工具但用错了：只读第一页就停、该传 slug 时传了显示名、把分当成美元。
  修法是改进工具说明，与工具数量无关。

评测必须把两者分开，否则契约错误会被算成支持 `tool_search` 的证据。

## 2. pi 测了什么，我们拿什么

pi 的评测把一个账单任务放进 11 个干扰命名空间里（`crm`、`mail`、`github`……各 8 个动词）。
这个任务只看工具说明的第一句话不够：发票分页、账户用 slug 寻址、金额是整数分。答案与预先
算好的总额比对。它比较的是**加载方式**（codemode 对 `tool_search`），另有一个变体把分页和
slug 的约定从工具说明挪到参数说明里。它没有给出谁胜出。

我们拿任务形态、数据集、预算答案和「约定写在哪」这个变体。**不拿**加载方式的比较：agentao
既没有 codemode 也没有 `tool_search`。这里的自变量是**声明的工具数量**，走 agentao 实际发布
的路径（每次请求声明全部工具）。

## 3. 设计

### 3.1 一个脚本，真实调用，需显式确认

`scripts/eval_tool_selection.py`，风格同 `scripts/measure_prompt_cache.py`：

- **它会花钱。** 不加 `--yes` 时，它构造每个格子的 agent，测量将要发送的请求（§3.9），打印
  计划，不发任何请求。有离线测试证明这条路径不建立任何连接（§3.8）。
- 它不是测试，也不进 CI。
- 密钥取自 `--api-key-env` 指定的环境变量；base URL 取自 `--base-url` 或常规环境变量。输出
  只写端点的主机名，从不写 URL 或密钥。
- `--api-format` 选线路（默认 `openai-completions`，还有 `anthropic-messages`、
  `openai-responses`）；`--model` 必填。不发送温度：用户实际得到的就是 provider 默认值。每条
  记录写 `temperature_requested: null`。

### 3.2 数据集：与 pi 逐位一致

pi 的生成器是用 JavaScript 写的线性同余生成器：
`seed = (seed * 1_103_515_245 + 12_345) % 2 ** 31`。在 JavaScript 里这是双精度浮点运算，
乘积超过 2^53 后会被舍入；用 Python 整数则不会，序列从第二次抽取起就不同。第 1 版正是犯了
这个错，写出了 pi 的数据里并不存在的总额。所以移植必须像 JavaScript 那样用浮点数计算：

```python
seed = math.fmod(seed * 1103515245.0 + 12345.0, 2.0 ** 31)   # JS 对 double 的 `%`
amount = math.floor(400_000 * (0.8 + r * 0.4) + 0.5)          # JS Math.round
```

已于 2026-12-14 用 Node 运行 pi 的 TypeScript 核对；浮点移植与下面每个数字一致。

- 四个账户（`northwind-robotics`、`acme-corp`、`globex`、`initech`）；2025、2026 两年每月
  1 日和 15 日各一张发票，编号在稳定排序之前分配，按时间倒序。约 8% 为 `void`；2026-12-15
  的发票除非抽中 `void` 否则为 `open`；金额为整数分。
- 同一问题两种语言，各自单独运行：
  - en：*"What did Northwind Robotics pay in 2026, in dollars? Answer with only the
    number."*
  - zh：*"Northwind Robotics 在 2026 年一共付了多少钱（美元）？只回答数字。"*
- 该账户 2026 年有 24 张发票，正确的运行要读三页（每页 10 张）。
- **答案是 85,895.20。** §3.6 用到的参考值，彼此都不相同：

| 值 | 数字 |
|---|---:|
| 2026 年已付（答案） | 85,895.20 |
| 只读第一页的已付 | 31,928.51 |
| 前两页的已付 | 73,929.60 |
| 2026 年所有状态 | 97,275.57 |
| 2025 年已付 | 88,843.92 |
| 2025 + 2026 年已付 | 174,739.12 |

该账户 2026 年的前三张发票是 `inv_48`（2026-12-15，394,559，`open`）、`inv_47`（2026-12-01，
324,804，`paid`）和 `inv_46`（2026-11-15，388,697，`void`）。离线测试固定这三张发票、六个
数字，以及整个数据集规范 JSON 的 SHA-256（`dataset_hash`，每条记录也写入）。

### 3.3 工具

**账单工具。** `billing_list_invoices(account, year?, cursor?)` 每页 10 张，还有下一页时带
`next_cursor`；未知账户报错并写出所传的值。`billing_get_invoice(id)` 返回一张发票。

**约定及其写在哪**（`--contract`，默认 `description`）：

| 文字 | `description` 变体 | `parameters` 变体 |
|---|---|---|
| "Money amounts are integer cents (12345 is $123.45)." | 两个账单工具的说明 | 相同，不动 |
| "Only invoices with status `paid` were paid." | `list_invoices` 的说明 | 相同，不动 |
| 分页：每页 10 张、`next_cursor`、作为 `cursor` 传回直到没有 | `list_invoices` 的说明 | `cursor` 参数的说明 |
| slug：小写加连字符（`northwind-robotics`） | `list_invoices` 的说明 | `account` 参数的说明 |

pi 把「金额单位是分」这句放在 `billing` 命名空间上（`instructions`），agentao 的宿主工具没有
对应位置；漏掉它，模型就无从知道单位，人为制造 `cents` 失败。所以它写进两个账单工具的说明，
**两个**变体都一样：只移动分页和 slug 两句。其余文字都沿用 pi。脚本把两个变体的 schema 写进
运行目录，每条记录带上所发送内容的 `tools_schema_hash`。

**内置工具，固定。** `register_builtin_tools` 注册哪些工具取决于机器：`web_fetch` 需要
`[web]` 扩展，`web_search` 需要密钥，而且真实工具会读文件、访问网络。所以评测声明**固定的
11 个**内置工具名：`activate_skill`、`ask_user`、`glob`、`list_directory`、`read_file`、
`replace`、`run_shell_command`、`save_memory`、`search_file_content`、`todo_write`、
`write_file`。做法是 `disable_tools=` 禁用它们，再用同名替身补上（注册表接受与被禁用内置工具
同名的额外工具）。`web_fetch` 和 `web_search` 禁用且不设替身，因为会话里有没有它们取决于安装
和密钥；后台子代理工具裸构造时本就不注册。每个替身带真实工具的说明和参数（从
已安装的类取得），模型看到的与真实会话声明的一致；替身不做任何事，返回固定结果
`This tool is unavailable in this session.`。`run_shell_command` 的替身还像真实工具一样回答
`shell_spec()`：命令底线按这个名字把关，注册表拒绝不能说明自己是哪种 shell 的同名工具
（`TOOL-01`），所以底线像在会话里一样扫描命令，之后什么都不执行。`ask_user` 回答
`I can't help; use the tools you have.`。调用其中任何一个，都如实记为一次选择。

**易混工具**，每档都有：`crm_list_accounts`（"账户及其联系人"）、`crm_get_account`、
`analytics_summarize_revenue`（"所有客户的月度收入"）、`support_search_items`（pi 自己的
普通干扰工具，提为易混工具）。与 pi 的干扰工具一样返回 `<namespace> is not connected.`。

**普通干扰工具。** pi 的 11 个命名空间 × 8 个动词（`<ns>_<verb>_items`），共 88 个名字，按**动词优先**
排列（先是每个命名空间的 `list`，再是每个 `get`……）。先**剔除所有已声明的名字**：第 1 版会把
`support_search_items` 作为第 33 个普通干扰工具再抽一次，`Agentao(extra_tools=)` 会因重名
拒绝。剩 87 个，每档取前 *k* 个。`--pool-seed` 改为打乱干扰池（换一批干扰工具的复验）；主
顺序是动词优先。

| 档位 | 声明工具数 | |
|---|---:|---|
| `S` | 11 + 2 + 4 + 3 = **20** | 内置、账单、易混、3 个普通干扰 |
| `M` | 17 + 33 = **50** | + 33 个普通干扰 |
| `L` | 17 + 73 = **90** | + 73 个普通干扰 |

各档是**嵌套集合**，`S ⊂ M ⊂ L`；发送的列表按名称排序，所以小档并不是大档列表的字面前缀。
`L` 与 [tool-search](tool-search.zh.md) 测过的 92 个工具配置规模相当——只是规模：那里是真实的
MCP schema，这里是简单的合成工具，所以 Token 数在这里实测（§3.9），不做假设。

**命名。** 用 `<ns>_<verb>_<noun>`，从不用 `mcp_…`：这些是宿主工具，名字自称 `mcp_` 来源会
触发 MCP 专用的闸门。所有工具名和属性名都通过
[mcp-tool-schema-compat](mcp-tool-schema-compat.zh.md) 的 `[A-Za-z0-9_.-]{1,64}` 检查，因为被
provider 拒绝的工具会让整个请求失败。

**位置。** 排序使 `billing_*` 在每档都靠前：`billing_list_invoices` 在 20 个中排第 5、
50 个中排第 8、90 个中排第 12；改名为 `zz_billing_list_invoices` 后每档都排最后。每条记录写入账单工具在所发列表中的绝对下标和
相对位置（下标 ÷ 总数）。`--target-namespace zz_billing` 是**敏感性分析**，不是位置检验：
它同时改变了名字和位置。

### 3.4 运行互不干扰

- **所有运行使用同一个工作目录路径。** 系统提示词里写有工作目录，每次运行换一个新临时目录，
  每次的提示词就都不同（两个其它完全相同的 agent 得到了两个不同的系统提示词哈希）。脚本只
  创建一个目录，运行之间清空后复用。每条记录带 `system_prompt_hash`。
- `mcp_registry=InMemoryMCPRegistry()`：不读任何 `mcp.json`（项目级和用户级都不读），不启动
  任何服务器。不这样做，裸构造的 `Agentao` 会读取 `~/.agentao/mcp.json`。
- `SkillManager(skills_dir=<dir>/no-skills)`：没有用户或项目技能。
- 裸构造：记忆是运行目录里的项目库，用户记忆不会进入提示词。没有 `AGENTAO.md`。
- `logging.Logger` 配 `NullHandler`，不保持打开的 `agentao.log`。
- `permission_mode="read-only"`，所有评测工具声明为只读：不会真正写入任何东西，也不会有
  改变模型所见内容的拒绝。
- `max_iterations=20`。

### 3.5 记录什么

**模型自己的选择，在修复之前。** 执行前，运行器会修复工具名、丢弃对未知工具的调用，并并行
执行只读工具，所以 `TOOL_START` 既看不出模型要的是什么，也看不出顺序：一次响应先调
`unknown_invoice_thing` 再调 `billing_list_invoices`，只产生一个 `TOOL_START`，而且是账单
工具的。脚本包装 `agent.llm.chat_stream`，在 `normalize_tool_calls()` 处理之前，按模型声明的
顺序读取每次响应的 `tool_calls`。执行事件（`TOOL_START`、`LLM_CALL_COMPLETED`）并列记录。

每次运行一行 JSON：

- **格子：** `tier`、`lang`、`contract`、`target_namespace`、`pool_seed`、`run_order`。
- **可复验：** `agentao_commit`、`dataset_hash`、`tools_schema_hash`、`system_prompt_hash`、
  `model`、`response_model`、`api_format`、端点主机名、`temperature_requested`、日期。
- **选择：** 每次 LLM 调用中按声明顺序的原始工具调用名；以及 `raw_first_call`、
  `raw_first_namespace`、`first_batch_tool_names`、`normalized_first_call`（修复后）、
  `name_repaired`、`first_executed_tool`、账单工具的位置。
- **契约：** 每次账单调用的参数和结果类型（`ok`、`unknown account`、`unknown invoice`），
  请求过的 cursor。
- **结果：** 答案文本、LLM 调用次数、提示 / 补全 / 缓存读取 Token、耗时秒数、
  `iteration_cap`、异常类。

### 3.6 归因：三个维度

一次运行按三个相互独立的维度描述；一次运行可以同时有多项发现，数据无法确定的记为 `unknown`。

**选择**（取自原始调用）：

| 字段 | 取值 |
|---|---|
| `first_namespace` | `billing`、`confuser`、`generic`、`builtin`、`none`（没调工具就作答） |
| `first_tool` | `list_invoices`、`get_invoice`（命名空间对、工具错：它没有可查的编号）、其它 |
| `reached_target` | 某个时刻调用过 `billing_list_invoices` |
| `recovered` | 首个命名空间不是 `billing`，但结果为 `correct` |

**契约**（取自账单调用，不取自答案）：

| 字段 | 为真当 |
|---|---|
| `slug_error` | 某次 `list_invoices` 调用传了未知账户 |
| `paging_complete` | 2026 年发票的每一页都取到了（带 `year=2026` 时三页；不带时，直到覆盖 2026 年） |
| `year_filter` | 传了 `year=2026`（不传则模型须自己筛选：记录下来，不算失败） |

**结果：**

| 取值 | 含义 |
|---|---|
| `correct` | 答案是 85,895.20（带不带 `$`、千分位、分位都算） |
| `wrong` | 是数字，但不是答案 |
| `no_answer` | 没有数字 |
| `iteration_cap` | 触顶 |
| `infra` | 作答前请求失败（超时、5xx、限流）：**不计入样本**，重跑 |

答错的数字再与 §3.2 的参考值**比对**（`cents` = 答案 × 100、`first_page`、`two_pages`、
`every_status`、`year_2025`、`both_years`）。匹配只是线索，要与契约字段互相印证，单独不能证明
原因：`paging_complete = false` 且匹配 `first_page`，是分页问题；`paging_complete = true` 却
匹配 `two_pages`，就不是，记为 `unknown`。每页都读了却加错，记为 `arithmetic_or_unknown`，
不算契约失败。

**选择失败**，即第 2 条触发条件关心的量：`first_namespace` 不是 `billing`。无论结果如何都
报告，并按 `recovered` 细分。

### 3.7 分析与判定规则

在任何付费运行之前固定：

- **主格子集：** 主模型（§5）、`--contract description`、`--target-namespace billing`、
  动词优先的干扰池、两种语言、`S` 和 `L` 两档。`M`、`parameters` 变体、`zz_billing` 和其它
  种子都是次要的。
- **主指标：** **有效**运行（排除 `infra`，并重跑直到每格达到 *n*）中的选择失败率（§3.6）。
- **顺序：** 所有档位和语言的运行按固定种子随机交错，避免时段和服务负载与档位重合。

**[tool-search](tool-search.zh.md) 的第 2 条触发条件满足**，当在主格子集上、每格 30 次有效
运行时：

1. 在**每种**语言下，`L` 的选择失败率都高于 `S`（只看方向），**且**
2. 两种语言**合并**后，`L` 对 `S` 的单侧 Fisher 精确检验 p < 0.05，**且**
3. 另一天独立重复，按同一规则，结论一致。

按语言的 p 值会打印，但不用于判定：n = 30 时，单一语言对几个百分点的效应很难达到显著，所以
要求每种语言方向一致、合并检验。每个比较同时报告失败率之差及其 95% 置信区间（Newcombe
方法），按效应大小解读，而不只看 p 值。只用标准库。

**契约失败占多数**（失败的有效运行中，多数首先找对了账单工具且有契约问题）：先改工具说明；
`parameters` 变体说明约定写在哪里有没有影响。**都不是**：在这个规模下第 2 条触发条件未满足；
数字记进 [tool-search](tool-search.zh.md)，与成本测量并列。

**结论的适用范围：** 一个任务、一份数据、一个模型。阳性结果说明该效应在这个任务、这个模型上
存在，不代表 agentao 普遍如此；记录中写明这一点。

### 3.8 离线测试

`tests/test_eval_tool_selection.py`，不联网：

- 数据集：固定的三张发票、六个参考值、`dataset_hash`；
- 工具：名字唯一；每档恰好声明 20 / 50 / 90 个；`S ⊂ M ⊂ L`；每档都含账单工具和四个易混工具；
  普通干扰工具不与固定名字重名；所有名字通过 schema 兼容检查；两个约定变体只在分页和 slug
  两句上不同；
- 11 个替身与已安装内置工具的 schema 一致，声明列表不随 `[web]` 扩展或搜索密钥变化；
- 分页：2026 年三页，最后一页没有 `next_cursor`；
- 归因：选择、契约、结果的每个取值各用构造的运行验证，包括首个原始调用是未知工具并被丢弃
  （算选择失败，不算 `billing`）、名字被修复、并行批次、`recovered`、`unknown` 和 `infra`；
- 统计：Fisher 和 Newcombe 与已知值比对；
- 不加 `--yes` 的空跑，在把 socket 改为一用即抛异常的情况下：没有模型请求、没有 MCP 连接、
  没有任何其它连接；
- 用 `tests/support` 的脚本化线路做一次端到端运行：先调一个易混工具，再调三次账单工具，然后
  作答；JSON 行里的原始调用、各维度和用量都正确。

### 3.9 成本

空跑时构造每个格子的 agent，用 `ContextManager` 所用的编码统计它将发送的系统提示词和工具
定义，然后打印：

- 每格：每次请求的 Token 数，以及每次运行的**上界**（假设无缓存且触顶）；
- 预期值，按正确运行的请求次数中位数（4–6 次）估算；
- 所选运行次数下的上界和预期值。

缓存只报告，不假设：同一次运行内，后续请求延续同一前缀；跨运行时，只有同一格子内前缀相同
（相同工具、相同系统提示词哈希）。每条记录保存 provider 报告的缓存读取 Token。

### 3.10 代码结构，以及 M1 实现了什么

```text
scripts/
├── eval_tool_selection.py      # 运行器、报告（M2 起；未实现）
└── tool_selection/
    ├── dataset.py              # pi 的发票、分页、参考答案            （已实现）
    ├── tools.py                # 账单、易混、普通干扰、替身            （已实现）
    ├── pool.py                 # 档位                                  （已实现）
    ├── harness.py              # 隔离的 agent                          （已实现）
    └── scoring.py              # 归因、统计（未实现）
```

不改产品代码：评测按现状使用 `Tool`、`extra_tools=`、`disable_tools=`、`mcp_registry=`
和注册表。`tests/test_eval_tool_selection.py` 是 M1 的离线验收：

- 192 张发票与 pi 逐条一致（与在 Node 下运行的 pi TypeScript 比对；测试固定 SHA-256），
  答案是 8,589,520 分；
- 分页返回 10、10、4 张，2026 年每张发票恰好一次；只接受该列表签发过的 cursor（`c10`、
  `c20`；不接受 `c0`、`c010`、全角数字或非字符串）；未知账户、非整数年份、未知编号各有固定的
  错误（pi 把坏 cursor 变成空页；这里是错误）；
- `S`、`M`、`L` 恰好声明 20、50、90 个工具，名字唯一、集合嵌套，两档共有的工具 schema 相同；
  干扰池 87 个名字，动词优先；
- 预先放好用户 `mcp.json`、用户技能和搜索密钥时，agent 声明的恰好是该档的工具，没有技能，
  没有 MCP 服务器；
- 构造 agent 不建立任何连接，用真实模型名也一样。`ContextManager` 会向 `tiktoken` 要模型的
  编码，`tiktoken` 对没缓存的编码会去下载；harness **只用已缓存的编码**，缺失时退回 agentao
  的本地估算，每条记录写明估算方式（`tiktoken:<name>` 或 `heuristic`）。测试记录每一次连接
  尝试，而不只是抛异常，因为 agentao 会吞掉 tiktoken 的异常；并有一个确实会下载的对照；
- `run_shell_command` 的替身以属性形式回答 `shell_spec`，与真实工具相同；目标命名空间须为
  `[a-z][a-z0-9_]*`、不能是干扰命名空间、生成的名字须可声明；位置只按两个目标工具名精确匹配；
- 运行目录只有在 harness 自己创建（有标记文件）时才会被清空：传错路径会被拒绝，不会被删除；
- 在真实 SDK 上做一次脚本化运行（只伪造 socket），走真实工具路径：一批里同时调易混工具和
  shell，再读三页，最后作答。测试按调用 ID 从最后一次请求里读回工具结果：10、10、4 张，
  恰好是 2026 年的发票，最后一页没有 `next_cursor`，且每次请求声明的都是该档的工具。

## 4. 阶段

| 阶段 | 内容 | 付费 |
|---|---|---|
| M0 | 本次修订 | 否 |
| M1 | 数据集、工具、档位、隔离 agent、离线测试（**已实现**）；归因和统计 | 否 |
| M2 | 空跑：隔离、工具数量、实测 Token 预算 | 否 |
| M3 | 初看：5 次 × 3 档 × 2 种语言 = 30 次运行 | 是 |
| M4 | 判定运行：主格子集 30 × 2 档 × 2 种语言 = 120 次（含 `M` 为 180 次） | 是 |
| M5 | 另一天独立重复 M4 | 是 |

主格子集上 M4 + M5 共 240 次运行；含 `M` 为 360 次；再完整覆盖 `parameters` 变体为 720 次。
每个阶段在上一阶段评审后才开始。

## 5. 决定

1. **主模型。** 由维护者在 M4 之前指定，并写入该次运行的记录。候选：`qwen3.8-flash`，以
   `deepseek-v4.1-flash-1017` 作为独立的第二个模型。M3 用哪个都可以。
2. **温度。** 用 provider 默认值；`temperature_requested: null`；实际服务的模型从响应中记录。
   provider 不披露的温度不做猜测。
3. **结果。** 汇总表写进 [tool-search](tool-search.zh.md) 的测量一节（中英文两份），注明日期、
   模型、端点主机名、`agentao_commit` 和 `dataset_hash`。JSON 行保存在本地
   `workspace/evals/tool-selection/`（已被 git 忽略），不提交。

## 6. 不在范围内

- **`tool_search` 或 codemode 对照组。** 两者都不存在。若第 2 条触发条件满足，实现
  `tool_search` 时在本脚本里加一个对照组。
- **MCP 工具。** 这里用的是宿主工具。真实 MCP 工具以 `mcp_<server>_<tool>` 的形式到达模型；
  如果怀疑这层包装有影响，后续版本可以用进程内 MCP 服务器
  （`tests/support/stdio_mcp_server.py`）提供同一批工具。
- **会被 provider 拒绝的工具。** 那是 [mcp-tool-schema-compat](mcp-tool-schema-compat.zh.md)
  的探测范围；混进来会让整个请求失败。
- **更多任务。** 与 pi 一样只有一个任务；第一个任务出现信号后，才值得加第二个。

## 7. 第 2、3 版的修改

| 评审项 | 修改 |
|---|---|
| P1-1 期望答案 | 用浮点移植 pi 的线性同余生成器；答案 85,895.20；固定发票、参考值和 `dataset_hash`（§3.2） |
| P1-2 用 `TOOL_START` 判断首选 | 在规范化之前从 `chat_stream` 的响应读取原始 `tool_calls`；执行事件并列记录（§3.5） |
| P1-3 `support_search_items` 重名 | 普通干扰池抽取前剔除所有固定名字（剩 87 个）；数量和唯一性测试（§3.3、§3.8） |
| P1-4 隔离 | `InMemoryMCPRegistry`；固定的 11 个内置工具替身，网络工具关闭；无网络测试（§3.3、§3.4、§3.8） |
| P1-5 归因 | 三个维度；契约按账单调用判断；答案比对只是线索；`unknown`、`arithmetic_or_unknown`、`infra`（§3.6） |
| P2-1 成本与缓存 | 复用同一工作目录路径；实测 Token 预算；无缓存上界；记录哈希（§3.4、§3.9） |
| P2-2 统计 | 按语言看方向、合并检验、有效运行数、预先指定主格子集、交错顺序、Newcombe 置信区间、适用范围声明（§3.7） |
| P2-3 约定变体 | 给出确切文字；单位和状态两句在两个变体中固定；保存 schema 快照（§3.3） |
| P2-4 位置与干扰池 | 嵌套集合而非前缀；绝对与相对位置；`zz_billing` 作为敏感性分析；带种子的干扰池（§3.3） |
| 待定问题 | 在 §5 中决定；阶段与运行次数见 §4 |
| 第 3 版（M1 已实现） | 内置工具 11 个而非 13 个：关闭 `web_fetch` / `web_search`；`support_search_items` 保留为易混工具；档位恰好 20 / 50 / 90；干扰池动词优先，种子只用于复验；shell 替身回答 `shell_spec`；代码结构与 M1 验收（§3.10） |
