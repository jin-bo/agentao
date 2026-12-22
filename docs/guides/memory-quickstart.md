# Memory Management Quick Start

Moved to **[CLI 6 · Memory](https://agentao.cn/en/cli/6-memory)** ([中文](https://agentao.cn/zh/cli/6-memory)), with the host view in [5.5 · Memory](https://agentao.cn/en/part-5/5-memory) ([中文](https://agentao.cn/zh/part-5/5-memory)). This guide moved into the developer guide. The headings below are kept so that old links still land on the right section. 本文已并入开发者指南；下面保留原标题，旧链接仍能落到对应小节。

## 心智模型

Moved to [English](https://agentao.cn/en/cli/6-memory#where-memory-lives) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E5%AD%98%E5%9C%A8%E5%93%AA%E9%87%8C)

## 5 分钟快速开始

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-show-the-files) · [中文](https://agentao.cn/zh/cli/6-memory#memory-%E6%9F%A5%E7%9C%8B%E6%96%87%E4%BB%B6)

### 1. 保存第一条记忆

Moved to [English](https://agentao.cn/en/cli/6-memory#what-the-agent-does-with-memory) · [中文](https://agentao.cn/zh/cli/6-memory#agent-%E6%80%8E%E4%B9%88%E4%BD%BF%E7%94%A8%E8%AE%B0%E5%BF%86)

### 2. 查看所有记忆

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-show-the-files) · [中文](https://agentao.cn/zh/cli/6-memory#memory-%E6%9F%A5%E7%9C%8B%E6%96%87%E4%BB%B6)

### 3. 搜索记忆（CLI 限定）

Removed in 0.6.0: `/memory search`. Open the file, or search it with any tool.

### 4. 按标签过滤

Removed in 0.6.0: tags. The files are plain Markdown.

### 5. 删除记忆（CLI 限定）

Removed in 0.6.0: `/memory delete`. Edit the file, or ask the agent to.

### 6. 查看状态

Removed in 0.6.0: `/memory status`. `/memory` shows each file's path and size.

## 自动召回是怎么工作的

Removed in 0.6.0: per-turn recall. Both files are in the prompt.

## 常用场景

Removed: illustrative chat transcripts. Each command has its own section in CLI 6.

### 场景 1: 项目信息管理

Removed: illustrative chat transcript.

### 场景 2: 用户偏好

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-show-the-files) · [中文](https://agentao.cn/zh/cli/6-memory#memory-%E6%9F%A5%E7%9C%8B%E6%96%87%E4%BB%B6)

### 场景 3: 临时笔记

Removed in 0.6.0: `/memory delete`. Edit the file, or ask the agent to.

### 场景 4: 审阅自动晶化的候选

Removed in 0.6.0: the crystallizer and its review queue.

## 命令速查

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-clear-clear-and-new) · [中文](https://agentao.cn/zh/cli/6-memory#memory-clear%E3%80%81-clear-%E5%92%8C-new)

## 最佳实践

Moved to [English](https://agentao.cn/en/cli/6-memory#pitfalls) · [中文](https://agentao.cn/zh/cli/6-memory#%E5%AE%B9%E6%98%93%E8%B8%A9%E7%9A%84%E5%9D%91)

### ✅ 好的做法

Moved to [English](https://agentao.cn/en/cli/6-memory#what-the-agent-does-with-memory) · [中文](https://agentao.cn/zh/cli/6-memory#agent-%E6%80%8E%E4%B9%88%E4%BD%BF%E7%94%A8%E8%AE%B0%E5%BF%86)

### ❌ 避免的做法

Moved to [English](https://agentao.cn/en/cli/6-memory#pitfalls) · [中文](https://agentao.cn/zh/cli/6-memory#%E5%AE%B9%E6%98%93%E8%B8%A9%E7%9A%84%E5%9D%91)

## 备份与迁移

Moved to [English](https://agentao.cn/en/cli/6-memory#back-up-and-move-memory) · [中文](https://agentao.cn/zh/cli/6-memory#%E5%A4%87%E4%BB%BD%E4%B8%8E%E8%BF%81%E7%A7%BB%E8%AE%B0%E5%BF%86)

## 疑难解答

Moved to [English](https://agentao.cn/en/cli/6-memory#troubleshooting) · [中文](https://agentao.cn/zh/cli/6-memory#%E6%95%85%E9%9A%9C%E6%8E%92%E6%9F%A5)

### Q: 记忆没有保存？

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-doesn-t-reach-the-prompt) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E6%B2%A1%E8%BF%9B-prompt)

### Q: 搜索找不到记忆？

Removed in 0.6.0: `/memory search`. Open the file, or search it with any tool.

### Q: AI 没有引用我之前保存的记忆？

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-doesn-t-reach-the-prompt) · [中文](https://agentao.cn/zh/cli/6-memory#%E8%AE%B0%E5%BF%86%E6%B2%A1%E8%BF%9B-prompt)

### Q: `/memory delete <key>` 没删掉条目？

Removed in 0.6.0: `/memory delete`. Edit the file, or ask the agent to.

### Q: `/memory clear` 是不是会清掉跨会话记忆？

Moved to [English](https://agentao.cn/en/cli/6-memory#memory-clear-clear-and-new) · [中文](https://agentao.cn/zh/cli/6-memory#memory-clear%E3%80%81-clear-%E5%92%8C-new)

## 下一步

Moved to [English](https://agentao.cn/en/cli/6-memory#where-to-go-next) · [中文](https://agentao.cn/zh/cli/6-memory#%E6%8E%A5%E4%B8%8B%E6%9D%A5%E8%AF%BB%E4%BB%80%E4%B9%88)
