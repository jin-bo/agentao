---
status: deferred
---

# 工具搜索：按需加载的工具发现机制

**状态：** 设计草案。决策时间 2026-05-24。实现推迟，直到触发条件（见下文）满足。
**2026-08-03 更新**：补入 pi-mono 作为第二个参考实现 —— 它**不改变决策**，且其驱动力
是 provider 主导而非工具列表膨胀，因此不构成触发条件的第二个实例。**2026-10-03 已测量**（见下文“测量”）：六个服务器
配置下的开销已有数字；尚未观察到任何触发条件。**2026-12-17 已测量选择准确率**（M3 初看，见下文“选择准确率”）：两个模型在最多 90 个工具时都没有首选错工具；第 2 条仍未满足，M4 暂缓。**2026-10-05 更正**：激活模型 (c) 原文写作在
「agentao 的 chat-completions 单路径」上不可用。0.5.3 新增 `anthropic-messages` 与
`openai-responses` 两条线路后，这一说法已不成立；§4 与「第三种激活模型」现已写明 (c)
适用于哪些线路。「待定问题」新增一条压缩相关问题。两处都不改变决策。
**读者：** 关注 MCP / 插件工具数膨胀带来的工具列表预算压力的 agentao 维护者。
**配套：** `tool-search.md`（英文版）。

## 问题

`ToolRegistry.to_openai_format()`（`agentao/tools/base.py:244-263`）每轮都把所有
注册工具的 `{name, description, parameters}` 整体输出，按字母序排序以保证缓存
前缀稳定。所有原生 `Tool`、所有 `AsyncToolBase`、以及 MCP 桥接进来的工具
（`agentao/mcp/tool.py:71-81`）都走这同一份列表。

当前规模下（约 15 个原生工具 + 轻量 MCP）这工作得很好。下面这些场景下就不行了：

- 同时接入多个 MCP server（filesystem + github + slack + 自研 = 轻松 60+ 个工具）。
- 插件生态形成，每个插件常态贡献 5–15 个工具。
- 长会话嵌入场景，用户会话中途动态接入新的 connector。

随工具数线性增长的开销：

1. **初始 prompt 的 token**：每个工具的 name + description + JSON Schema 都在
   缓存前缀里，但仍占用模型的上下文窗口。
2. **选择准确率**：扁平的大工具列表会损害模型的工具选择准确率，业界通常引用的
   实践拐点在 50 个工具左右。
3. **schema 注入成本**：MCP server 经常输出冗长的 schema——每个数百 token——
   而模型很少会真的去看。

agentao 当前**没有任何机制**支持「工具注册可调用，但初始 schema 不暴露给模型」。

## Codex 的设计（参考）

Codex 的方案由四部分组成（2026-05-24 在 codex 仓库 grep 验证）：

1. **`ToolExposure` 枚举**（`codex-rs/tools/src/tool_executor.rs:8-27`）：
   - `Direct`——初始列表里就有，模型可见。
   - `Deferred`——注册到 runtime，初始列表里没有，由 `tool_search` 发现。
   - `DirectModelOnly`——初始列表里有，但 code-mode 嵌套表格里没有（与 agentao
     无关；agentao 没有 code-mode）。
   - `Hidden`——注册到 runtime，模型完全不可见。

2. **`tool_search` 工具**（`codex-rs/core/src/tools/handlers/tool_search.rs`）——
   一个 `Direct` 工具，handler 用 **BM25**（Rust `bm25` crate）对 deferred 工具的
   搜索文本排序，返回匹配的 `LoadableToolSpec` 给下一轮模型调用。

3. **决策规则**（`codex-rs/core/src/mcp_tool_exposure.rs:17-48`）：
   `should_defer = search_tool_enabled && (always_defer_flag || tool_count >= 100)`。
   Multi-agent v2 的 5 个工具家族（`SpawnAgent`、`SendInput`、`ResumeAgent`、
   `WaitAgent`、`CloseAgent`）在 search + namespace 都开时硬编码为 `Deferred`。
   原生工具（shell、apply_patch 等）永远 `Direct`。

4. **空集时不注册**：`append_tool_search_executor`
   （`codex-rs/core/src/tools/spec_plan.rs:780`）在没有任何 deferred 工具时跳过
   `tool_search` 的注册——低规模零成本。

配套的 `request_plugin_install` 工具处理「插件尚未安装」流程，依赖 codex 的插件
市场，本设计不涉及。

## pi-mono 的设计（第二参考）

2026-08-03 补入；已在 pi-mono 树 `aa0ec808b` 上核验。

pi-mono 解决同一问题，但**分解方式实质不同**：harness 只拥有「切分 + 序列化」，
搜索本身根本不在核心里。

1. **`splitDeferredTools`**（`packages/ai/src/utils/deferred-tools.ts` —— 整个机制，
   39 行）。无状态；每次请求都从 transcript 重新推导切分。返回
   `{immediate, deferred}` —— `immediate` 进请求的工具前缀，`deferred` 内联注入到
   「它被加载的那个 transcript 位置」。一个工具保持 deferred，**直到模型真的调用
   了它**，之后毕业进 immediate。

2. **契约只有一个可选字段** —— `ToolResultMessage.addedToolNames?: string[]`
   （`packages/ai/src/types.ts:428`）。它的注释**就是**降级规则："Providers with
   native deferred tool loading use this as the load point; other providers ignore
   it and use `Context.tools` normally."

3. **三种 provider 序列化，各自能力门控：**

   | Provider | 门控 | 线上形态 |
   |---|---|---|
   | OpenAI Responses | `supportsToolSearch`（`types.ts:589`） | 合成 `tool_search_call` + `tool_search_output`，`execution: "client"`（`api/openai-responses-shared.ts:305-331`） |
   | Anthropic Messages | `supportsToolReferences`（`types.ts:647`） | tool result 里的 `tool_reference` 块；一方 Claude 4.5+ 默认 true，Haiku / 更老 / 三方 false |
   | Kimi | `deferredToolsMode: "kimi"`（`types.ts:569`） | provider 专有序列化 |

   门控关闭 → `splitDeferredTools` 把一切都当作 `immediate` 返回
   （`deferred-tools.ts:15`），即与今天行为完全一致。另注意
   `api/anthropic-messages.ts:956-958` 的空前缀护栏：若**所有**工具都被判为 deferred，
   会被提回 immediate，而不是发一个空工具列表。

4. **核心里没有 `tool_search` 工具。** pi 的内建工具是
   bash/edit/find/grep/ls/read/write（`packages/coding-agent/src/core/tools/`）；
   对该目录 `grep -rln tool_search` 零匹配。全树唯一注册 `tool_search` 的地方是
   `examples/extensions/kimi-deferred-tools.ts`，一个约 60 行的**示例扩展**，其全部
   搜索逻辑是 `params.query.toLowerCase().includes("calc")`。它跑在
   `getActiveTools()` / `setActiveTools()` 上（`core/extensions/types.ts:1331,1337`）。

### 这对 agentao 意味着什么

两个方向相反的发现。

**支持轻型形态。** agentao 已经拥有 pi 的 userland 那一半：`add_tool` /
`remove_tool`（`agentao/agent.py:895,934`，runtime-tool-injection 已落地）就是
`setActiveTools` 的同一原语，而 `enabled_tools` 已经是对输出列表的一道剪枝。若搜索
策略归宿主代码，那么「Schema（实现时）」的 **§3**（核心 `ToolSearchTool` +
`rank-bm25`）与 **§5**（MCP defer 阈值）都可以离开关键路径 —— harness 只需要
exposure 维度（§1）和 `to_openai_format` 过滤（§2）。

**反对。** pi 的机制价值来自 **provider 原生**的 deferred 加载，而这恰恰是 agentao
无处安放的东西。pi 为此付出的代价是一张按模型的能力表（横跨两个 API 家族的三个开关，
外加一个 Kimi 专有模式）和三套独立序列化。agentao 按设计是 provider 中立的，只驱动
一条 chat-completions function-calling 路径；那里没有 `tool_search_output` 这种 item
类型可发。没有 provider 原生的加载点，deferred 工具除了「tool result 里的散文」无处
可搭 —— 而那正是本草案的 §4(a)。

**所以 pi-mono 并不降低 agentao 的实现成本。** 它提供的是一个更锐利的 §4（见下），
外加一条关于「别把它当需求证据」的提醒：pi 的驱动力看起来是 **provider 主导** ——
OpenAI 与 Anthropic 上线了原生 deferred-tool 能力，pi 去适配 —— 而不是工具列表膨胀。
因此它**不**构成本文档触发条件的第二个实例。

### 第三种激活模型

下文 §4 列了无状态 (a) 与有状态 (b)。pi-mono 两者都不是：

- **(c) transcript 携带**。tool result 声明 `addedToolNames`；随后由 **provider
  适配层**在那个 transcript 位置注入真正的 API 级工具定义。模型收到的是真工具定义
  而非描述它们的散文，且请求的工具前缀保持逐字节不变 —— 于是会话中途加载工具不会
  打掉 prompt 缓存。

草案的 (a) 说历史「自然带着规格」。(c) 是这句话的严格形式：是定义而非描述，且有明确
的加载点。**在 provider 支持的地方**它是更好的设计，不支持的地方则不可用。agentao 的三条线路中，
两条有 provider 原生的加载点 —— `anthropic-messages`（`defer_loading` + `tool_reference`）
与 `openai-responses`（工具搜索加 `tool_search_output`）；pydantic-ai 两条都在用
（`pydantic_ai_slim/pydantic_ai/models/anthropic.py`、`models/openai.py`）。默认线路
`openai-completions` 没有。

## 决策

agentao **采纳设计，但推迟实现**，直到出现真实触发信号。触发条件是二值的：

> 某个具体的嵌入场景报告了可度量的工具列表膨胀问题——token 预算压力、有 eval
> 证据的选择准确率退化、或用户可见的延迟——并且原因来自 MCP / 插件工具数。

在此之前，本文档是「束之高阁的规格」。过早实现会引入一个没有度量级用户的
工具暴露维度，让今后每次工具改动都更复杂，换来的是没人要求过的收益。

这个立场与 [Codex 反向评审](codex-reverse-review.md) 一致：codex 的设计是被
他们的 connector 市场 + multi-agent v2 驱动的；这两样 agentao 都没有。

## Schema（实现时）

### 1. `Tool` 上增加 exposure 维度

在 `_BaseTool` 上加一个 property，让 `Tool` 和 `AsyncToolBase` 都继承：

```python
class ToolExposure(str, Enum):
    DIRECT = "direct"     # 默认，保持当前行为
    DEFERRED = "deferred" # 注册可调用，但初始 schema 不暴露
    HIDDEN = "hidden"     # 注册可调用，永远模型不可见

class _BaseTool:
    @property
    def exposure(self) -> ToolExposure:
        return ToolExposure.DIRECT
```

跳过 `DirectModelOnly`——agentao 无 code-mode。

### 2. `ToolRegistry.to_openai_format()` 过滤

在现有列表推导（`agentao/tools/base.py:259-263`）里加一行条件：

```python
return [
    tool.to_openai_format()
    for tool in sorted(self.tools.values(), key=lambda t: t.name)
    if (plan_mode or tool.name not in self._PLAN_ONLY_TOOLS)
    and tool.exposure is ToolExposure.DIRECT
]
```

字母序排序的缓存前缀不变性保持不变。

### 3. `tool_search` 工具本身

一个 agentao 原生 `Tool`（不是 MCP，不是插件），ToolRegistry 在「至少有一个
注册工具的 `exposure == DEFERRED`」时自动注入：

```python
class ToolSearchTool(Tool):
    name = "tool_search"
    description = (
        "Search deferred tools by name/description. "
        "Returns matching tool specs; they become callable on the next turn."
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "default": 8},
        },
        "required": ["query"],
    }
```

**后端**：起步用 `rank-bm25`（PyPI，纯 Python，约 200 行），对
`{name} {description} {tags}` 建索引。原因：与 codex 同一算法、不引入 Rust 工具链、
未来质量不够可替换为 tfidf 或向量检索。每轮重建索引——百级工具规模是微秒级。

### 4. 激活模型

三个候选 ——(c) 于 2026-08-03 从 pi-mono 补入，agentao 哪些线路能承载它见该节：

- **(a) 无状态**：`tool_search` 在返回结果里携带匹配的工具规格。模型下一轮直接
  按名调用，dispatcher 本来就能跑（工具一直注册着）。历史里上一条 `tool` 消息
  自然带着规格。
- **(b) 有状态**：`tool_search` 在 session 上标记「已提升」的工具；
  `to_openai_format` 在后续轮里把它们包含进来直到 session 结束。

- **(c) transcript 携带**（pi-mono）：tool result 声明哪些名字变得可加载；provider
  适配层在该 transcript 位置注入真正的工具定义，工具前缀保持逐字节不变。需要
  provider 原生的加载点（`tool_search_output` / `tool_reference`）。`anthropic-messages`
  与 `openai-responses` 线路有，默认的 `openai-completions` 线路没有。

**推荐 (a) 无状态**。更简单。没有 session 状态分歧。不需要设计 replay /
compaction 的交互。与 codex 行为一致——codex 也是通过搜索结果重新注入，不是
持久状态。(c) 在 provider 支持处严格更优。agentao 自 0.5.3 起已有这两条路径，所以触发条件一旦满足，
应按线路选择：`anthropic-messages` 与 `openai-responses` 用 (c)，`openai-completions` 用 (a)。
适配层边界本来就合适：历史保持 OpenAI 形状，各适配器只翻译发出的副本，加载点属于适配器的职责。

### 5. MCP 默认决策规则

照搬 codex 模式，阈值取适合 agentao 的值：

```python
DEFAULT_MCP_DEFER_THRESHOLD = 50  # codex 用 100；起点更低
```

原生工具默认 `Direct`。插件工具默认 `Direct`。MCP 工具总数过阈值时自动 defer，
**或者**宿主显式配置 defer。宿主可以通过 registry 逐个覆盖。

### 6. 宿主选项

加入嵌入式 harness 契约：

```python
agent = Agentao(
    ...,
    tool_exposure_policy=ToolExposurePolicy(
        auto_defer_mcp_threshold=50,
        always_defer_plugins=False,
    ),
)
```

默认策略：不到阈值不 defer。现有嵌入场景行为不变。

## 本文档不是什么

- **不是 code mode**。Code mode 是 codex 的另一个设计（一个 freeform `exec` 工具
  + 嵌入 V8）。agentao 走 chat-completions function-calling 路径，不支持 freeform
  工具，重构代价大；V8 嵌入也不在 roadmap 上。
- **不是插件市场**。Codex 的 `request_plugin_install` 流程假设有可安装插件市场。
  agentao 的插件模型是本地文件型。
- **不是向量检索系统**。BM25 在「这事真值得做」的规模（几十到低百量级工具）下
  足够了。
- **不是逃避工具预算讨论的借口**。如果某个嵌入场景真的工具列表炸了，第一反应
  通常是「砍 MCP server」或「把嵌入拆成专注的小 agent」，而不是「加
  `tool_search`」。

## 测量（2026-10-03）

用 `scripts/measure_tool_tokens.py` 测量，不发出任何模型请求。它统计
`ToolRegistry.to_openai_format()` 返回的工具列表，按 `tiktoken` `o200k_base`
计数，MCP 工具按 `mcp_<server>_<tool>` 包装后的形式计算。其他 provider 的分词不同，
这些数字只表示相对大小。

| 配置 | 工具数 | 工具定义 Token | 加系统提示词 |
| --- | ---: | ---: | ---: |
| 仅内置工具 | 13 | 2,864 | 6,606 |
| 内置工具 + 6 个公开 MCP 服务器 | 92 | 17,838 | 21,579 |

六个服务器（固定版本）：`playwright`（25 个工具，4,925 Token）、`github`（26 个，
4,915；这是已归档的 npm 版服务器，GitHub 当前的服务器只会更多）、`filesystem`（14 个，
2,166）、`memory`（9 个，1,277）、`sequential-thinking`（1 个，954）、`fetch`
（1 个，305）。这 76 个 MCP 工具共 14,543 Token，每个工具中位数 170；3 个资源工具另加
432。最大的内置工具是 `run_shell_command`，547。

对照默认 200,000 Token 窗口：

- 仅内置工具（含系统提示词）时，每次请求占窗口 3.3%。六个服务器时占 10.8%。其中仅工具
  定义一项，就占微压缩触发前（55%，即 110,000 Token）请求可用空间的 16%。
- 工具定义位于缓存前缀内且按名称排序；在支持缓存的端点上，后续请求从缓存读取。
- 压缩阈值已经计入这部分：首次响应之后，阈值以 provider 返回的 `prompt_tokens`
  为锚点，其中包含工具列表。只有会话的第一次请求使用不含工具定义的本地估算。
- 在此配置下，`tool_search` 最多能节省约 MCP 部分，即每次请求 14.5k Token，
  还要减去搜索工具自身的定义和按需加载的工具。

对照下面的触发条件：第 1 条未满足。六个服务器的配置超过 30 个 MCP 工具，开销也可度量，
但它是人为构造的；没有真实嵌入场景报告过（2026-10-03 检索 issue），进行测量的机器上，
维护者的项目也未配置 MCP 服务器。第 2 条当时未测量；M3（2026-12-17，见下文）未观察到选择错误。第 3 条未满足，agentao
没有插件工具注册机制。决策不变。今后出现第 1 条的报告时，可以与这些数字对照。

### 选择准确率：M3 初看（2026-12-17）

第 2 条触发条件，用 [tool-selection-eval](tool-selection-eval.zh.md) 的 M3 阶段测量：
每格 5 次 × 3 档 × 2 种语言（en、zh）= 每个模型 30 次运行；一个任务（汇总一个客户的发票），
契约 `description`，线路 `openai-completions`，provider 默认温度。agentao `main@7dee56ae`，
数据集哈希 `4664448f…5983c`。每个模型是独立的实验，两者从不合并统计。一格中两个数字为 en / zh。

| 模型（端点 host） | 档位 | 工具数 | 有效运行 | 首次调用选错 | 答案正确 | 调用次数中位数 | 输入 Token 中位数 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `qwen4-max` (`dashscope.aliyuncs.com`) | S | 20 | 10 | 0 | 10 | 5 | 35,068 / 35,193 |
| | M | 50 | 10 | 0 | 10 | 4 / 5 | 34,465 / 44,517 |
| | L | 90 | 10 | 0 | 10 | 4 | 44,522 / 44,560 |
| `deepseek-v4-1-flash-261214` (`maas.tensormaster.com`) | S | 20 | 10 | 0 | 9 | 5 | 33,941 / 33,870 |
| | M | 50 | 10 | 0 | 9 | 5 | 42,103 / 41,898 |
| | L | 90 | 10 | 0 | 9 | 6 / 5 | 65,689 / 52,626 |

- **两个模型在 20、50、90 个工具下都没有一次首选错工具。** 全部 60 次运行的首次调用都是
  `billing_list_invoices`，也没有发生工具名修复。全部 60 次运行记录的 `response_model` 均与请求模型一致。
- **三次错误均符合单位换算错误的特征。** DeepSeek 在 S en、M en、L zh 各有一次把 `85895.20` 答成
  `8589520`，且均已完整读取三页。具体原因尚未确定：这三次都写了包含 `/100` 的 Python 计算命令，
  但评测中的 shell 是替身，不会真正执行。现有 `parameters` 变体不改变金额单位说明，无法检验这一点。
- **用量：** Qwen 136 次模型调用，输入 121 万 Token（其中 111 万读自缓存）；DeepSeek 162 次，
  输入 142 万 Token（135 万读自缓存）。

**这是观察，不是判定。** 每格 5 次远低于判定规则要求的 30 次（L 减 S 为 +0%，每种语言的 95%
区间为 ±43%）。第 2 条触发条件**仍未满足**。M3 未观察到选择错误，样本量不足以排除工具数量增加
导致的准确率下降。目前没有进一步扩大实验的明确产品需求，M4、M5 暂缓（维护者，2026-12-17），
`tool_search` 继续保持 deferred。以后如需追加付费实验，先做 `billing` 工具位置的对照实验，其次是更接近
真实 MCP 工具体量的测试（90 个合成工具约 7.7k Token，上文 92 个真实工具为 17.8k）；主模型选
`qwen4-max`，DeepSeek 作为独立对照。JSON 行留在本地（`workspace/evals/tool-selection/`）。

## 实现的触发条件

实现启动需要满足**其中一条**：

1. 真实 agentao 嵌入场景报告 >30 个 MCP 工具同时接入并出现可度量的 token 预算
   压力。
2. 经验观察到选择准确率回归（eval 套件证据：错误工具选择率随工具数上升）。
3. agentao 引入一等公民的插件工具注册机制，且插件常态贡献 5+ 工具。

在此之前本文档记录设计，确保触发时实现以日为单位、不是周。

## 待定问题

- **阈值默认值**。Codex 用 100。agentao 用户群偏向更小嵌入；50 可能仍偏高。
  等真实信号到了再定。
- **按 server 粒度**。宿主能否「defer 这个 MCP server，但 direct 那个」？
  大概率要支持；需要 registry 侧的 UX。
- **工具搜索结果的形态**。返回完整 schema（大但一次往返）还是「name + 简短描述」
  （模型还得追问拿 schema）？Codex 返回完整 `LoadableToolSpec`。默认完整；
  如果成本大于收益再回退。
- **索引生命周期**。每轮重建（便宜简单）vs 缓存 + registry 变更时失效
  （更快、更多代码）。起步用每轮重建。
- **压缩后已发现的工具**。在 (a) 下，规格在一条 `tool` 消息里，会被压缩摘要掉；在 (c) 下，
  加载点是 transcript 中的一个位置，也会被压缩移除。两种情况下模型都可能丢失先前找到的工具。
  pydantic-ai 从历史推导已发现的集合，并在每个压缩边界重置
  （`pydantic_ai_slim/pydantic_ai/toolsets/_tool_search.py`），模型需要重新搜索。需决定 agentao
  是同样处理，还是把该集合带过摘要。
- **与未来 `Hidden` 维度的交互**。`Hidden` 是 exposure 的一个值，还是正交标志？
  倾向正交：`exposure=DIRECT, hidden=True` 与 `exposure=DEFERRED` 语义不同。
  与 Hidden 提案（来自 codex 反向评审的 Worth-Considering 项）一起定。

## 引用

- **Codex 实现（2026-05-24 验证）：**
  - `codex-rs/tools/src/tool_executor.rs:8-27`——`ToolExposure` 枚举。
  - `codex-rs/core/src/tools/handlers/tool_search.rs`——BM25 handler。
  - `codex-rs/core/src/tools/handlers/tool_search_spec.rs`——工具 schema +
    模型可见描述。
  - `codex-rs/core/src/mcp_tool_exposure.rs:17-48`——MCP defer 决策。
  - `codex-rs/core/src/tools/spec_plan.rs:762-781`——`append_tool_search_executor`。
  - `codex-rs/core/templates/search_tool/tool_description.md`——模型可见 prompt。
- **pi-mono 实现（2026-08-03 于 `aa0ec808b` 验证）：**
  - `packages/ai/src/utils/deferred-tools.ts`——`splitDeferredTools`，整个机制
    39 行。
  - `packages/ai/src/types.ts:428`——`ToolResultMessage.addedToolNames`，全部契约，
    降级规则就写在它的注释里。
  - `packages/ai/src/types.ts:589,647,569`——三个能力门控
    （`supportsToolSearch`、`supportsToolReferences`、`deferredToolsMode`）。
  - `packages/ai/src/api/openai-responses-shared.ts:305-331`——OpenAI
    `tool_search_call` / `tool_search_output` 的合成。
  - `packages/ai/src/api/anthropic-messages.ts:949-960`——Anthropic 路径及空
    immediate 列表护栏。
  - `packages/coding-agent/examples/extensions/kimi-deferred-tools.ts`——全树唯一的
    `tool_search`，形态是约 60 行的示例扩展。
  - `packages/coding-agent/src/core/extensions/types.ts:1331,1337`——
    `getActiveTools` / `setActiveTools`，userland 的激活面。
- **Agentao 触及面：**
  - `agentao/tools/base.py:198-263`——`ToolRegistry.to_openai_format`。
  - `agentao/mcp/tool.py:71-81`——`McpTool` 的 schema 桥接。
  - `agentao/agent.py:895,934`——`add_tool` / `remove_tool`，agentao 已有的、与 pi
    `setActiveTools` 对等的原语。
- **相关 agentao 设计：** [codex-reverse-review.md](codex-reverse-review.md)。
- **BM25 实现：** `rank-bm25`（PyPI，MIT 许可，纯 Python）。
