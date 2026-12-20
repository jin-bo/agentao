# Check claims about test runs

[中文版](README.zh.md) · [English guide, §5.7 recipe 5](../../developer-guide/en/part-5/7-plugin-hooks.md)

This opt-in plugin asks for one correction when a reply claims that tests ran or passed without supporting evidence. It recognizes a few English and Chinese phrases and simple Python and pytest commands. It cannot verify individual assertions.

For “All tests passed,” the latest recognized pytest result in the turn counts. A passing rerun supersedes an earlier failure, even if the two runs covered different tests. The plugin treats compound commands such as `cd pkg && pytest` as `other`, so they provide no evidence. Use a single command such as `pytest pkg` when it runs the same tests.

From the repository root on a POSIX system with Python 3.10+ available as `python3`, run the offline tests without an API key.

```sh
uv run python -m pytest -q tests/test_check_claims_example.py
```

Review [the script](check_claims.py) and [its hooks](hooks/hooks.json) before loading it. To enable it for one CLI session with your configured model, run

```sh
uv run --extra cli agentao --plugin-dir "$PWD/examples/check-claims"
```

The script stores short records under `$CLAUDE_PLUGIN_DATA/turns`. It deletes the log when it allows Stop or the session ends. Session startup removes logs older than 24 hours.
