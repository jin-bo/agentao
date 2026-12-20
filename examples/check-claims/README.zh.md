# 核对测试执行声明

[English](README.md) · [中文指南，§5.7 示例 5](../../developer-guide/zh/part-5/7-plugin-hooks.md)

这个插件按需启用。模型声称运行了测试或测试已通过，但本轮缺少相应证据时，插件最多要求更正一次。它只识别少量中英文说法和简单的 Python、pytest 命令，无法核实每条断言。

核对“所有测试都通过了”时，插件以本轮最后一次识别出的 pytest 结果为准。重跑通过会覆盖之前的失败，即使两次测试的范围不同。插件把 `cd pkg && pytest` 等复合命令归为 `other`，无法将其用作证据。如果测试范围相同，可以使用 `pytest pkg` 这样的单条命令。

在 POSIX 系统上，确保 `python3` 为 Python 3.10 或更高版本。从仓库根目录运行离线测试，无需 API 密钥。

```sh
uv run python -m pytest -q tests/test_check_claims_example.py
```

加载前请先检查[脚本](check_claims.py)和 [hook 配置](hooks/hooks.json)。配置好模型后，运行以下命令即可为本次 CLI 会话启用插件。

```sh
uv run --extra cli agentao --plugin-dir "$PWD/examples/check-claims"
```

脚本将简短记录保存在 `$CLAUDE_PLUGIN_DATA/turns` 下。放行 Stop 或会话结束时，脚本删除本轮台账。会话启动时会清理超过 24 小时的旧文件。
