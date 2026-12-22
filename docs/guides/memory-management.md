# Memory Management

Moved to **[5.5 · Memory](https://agentao.cn/en/part-5/5-memory)** ([中文](https://agentao.cn/zh/part-5/5-memory)) and **[CLI 6 · Memory](https://agentao.cn/en/cli/6-memory)** ([中文](https://agentao.cn/zh/cli/6-memory)). This guide moved into the developer guide. The headings below are kept so that old links still land on the right section. 本文已并入开发者指南；下面保留原标题，旧链接仍能落到对应小节。

## 存储架构

Moved to [English](https://agentao.cn/en/cli/6-memory#where-memory-lives) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E5%AD%98%E5%9C%A8%E5%93%AA%E9%87%8C)

### 数据库文件

Moved to [English](https://agentao.cn/en/cli/6-memory#where-memory-lives) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E5%AD%98%E5%9C%A8%E5%93%AA%E9%87%8C)

### 子 agent 的记忆边界

Moved to [English](https://agentao.cn/en/part-5/5-memory#sub-agent-memory-boundary) · [中文](https://agentao.cn/zh/part-5/5-memory#%E5%AD%90-agent-%E7%9A%84%E8%AE%B0%E5%BF%86%E8%BE%B9%E7%95%8C)

### SQLite 表结构

Removed in 0.6.0: the SQLite memory tables are no longer read.

## 四类数据

Moved to [English](https://agentao.cn/en/part-5/5-memory#markdown-memory-files) · [中文](https://agentao.cn/zh/part-5/5-memory#markdown-%E8%AE%B0%E5%BF%86%E6%96%87%E4%BB%B6)

### 1. Persistent Memories（持久记忆）

Removed in 0.6.0: structured records. A memory is a line in a Markdown file.

### 2. Session Summaries（会话摘要）

Moved to [English](https://agentao.cn/en/part-5/5-memory#session-summaries) · [中文](https://agentao.cn/zh/part-5/5-memory#%E4%BC%9A%E8%AF%9D%E6%91%98%E8%A6%81)

### 3. Recall Candidates（召回候选）

Removed in 0.6.0: per-turn recall. Both files are in the prompt.

### 4. Review Items（待审条目）

Removed in 0.6.0: the crystallizer and its review queue.

## 提示词注入

Moved to [English](https://agentao.cn/en/cli/6-memory#how-memory-enters-the-prompt) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E6%80%8E%E4%B9%88%E8%BF%9B%E5%85%A5-prompt)

### `<memory-stable>` 块

Moved to [English](https://agentao.cn/en/cli/6-memory#how-memory-enters-the-prompt) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E6%80%8E%E4%B9%88%E8%BF%9B%E5%85%A5-prompt)

### `<memory-context>` 块

Removed in 0.6.0: per-turn recall. Both files are in the prompt.

## LLM 工具（仅写入）

Moved to [English](https://agentao.cn/en/cli/6-memory#what-the-agent-does-with-memory) · [中文](https://agentao.cn/zh/cli/6-memory#agent-%E6%80%8E%E4%B9%88%E4%BD%BF%E7%94%A8%E8%AE%B0%E5%BF%86)

## CLI 命令（用户专用，不暴露给 LLM）

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-clear-clear-and-new) · [中文](https://agentao.cn/zh/cli/6-memory#memory-clear%E3%80%81-clear-%E5%92%8C-new)

## 最佳实践

Moved to [English](https://agentao.cn/en/cli/6-memory#pitfalls) · [中文](https://agentao.cn/zh/cli/6-memory#%E5%AE%B9%E6%98%93%E8%B8%A9%E7%9A%84%E5%9D%91)

### 使用描述性的 key

Removed: generic advice (use descriptive keys); keys are gone in 0.6.0.

### 用标签驱动 scope 和分类

Moved to [English](https://agentao.cn/en/cli/6-memory#what-the-agent-does-with-memory) · [中文](https://agentao.cn/zh/cli/6-memory#agent-%E6%80%8E%E4%B9%88%E4%BD%BF%E7%94%A8%E8%AE%B0%E5%BF%86)

### 更新记忆（相同 key 自动 upsert）

Moved to [English](https://agentao.cn/en/cli/6-memory#what-the-agent-does-with-memory) · [中文](https://agentao.cn/zh/cli/6-memory#agent-%E6%80%8E%E4%B9%88%E4%BD%BF%E7%94%A8%E8%AE%B0%E5%BF%86)

## 故障排除

Moved to [English](https://agentao.cn/en/cli/6-memory#troubleshooting) · [中文](https://agentao.cn/zh/cli/6-memory#%E6%95%85%E9%9A%9C%E6%8E%92%E6%9F%A5)

### 记忆未出现在提示词中

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-doesn-t-reach-the-prompt) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E6%B2%A1%E8%BF%9B-prompt)

### `/memory delete` 没有删除条目

Removed in 0.6.0: `/memory delete`. Edit the file, or ask the agent to.

### 会话摘要丢失

Moved to [English](https://agentao.cn/en/cli/6-memory#session-summaries-are-missing) · [中文](https://agentao.cn/zh/cli/6-memory#%E4%BC%9A%E8%AF%9D%E6%91%98%E8%A6%81%E4%B8%8D%E8%A7%81%E4%BA%86)
