# Agentao CLI — Quick Start Guide

> **Embedding `agentao` in a Python host instead of using the CLI?**
> See [developer guide Part 2 · Constructor Reference](../../developer-guide/en/part-2/2-constructor-reference.md) — that's the primary use case
> and has its own setup path. This guide covers the CLI only.

Get the CLI up and running in under 2 minutes.

## 1. Install

This guide drives the `agentao` console script, which lives in the `[cli]`
extra (rich, prompt-toolkit, readchar, pygments) starting in 0.4.0:

```bash
pip install 'agentao[cli]'
```

Plain `pip install agentao` installs the embedding-only core. See
[`migration/0.3.x-to-0.4.0.md`](../migration/0.3.x-to-0.4.0.md) if you
are upgrading from 0.3.x.

## 2. Set Up Your Provider Variables

Agentao requires **all three** provider variables at startup. Missing any of them raises `ValueError` immediately:

- `OPENAI_API_KEY` — your API key
- `OPENAI_BASE_URL` — API endpoint (e.g. `https://api.openai.com/v1`)
- `OPENAI_MODEL` — model name (e.g. `gpt-5.4`, no default)

```bash
printf "OPENAI_API_KEY=your-api-key-here\nOPENAI_BASE_URL=https://api.openai.com/v1\nOPENAI_MODEL=gpt-5.4\n" > .env
```

Or copy the example file if you have a source checkout:
```bash
cp .env.example .env
# Edit .env and fill in all three values
```

## 3. Run Agentao

```bash
agentao
```

## 4. Try It Out!

Once running, try these commands:

```
You: /help
```
Shows all available commands and features.

```
You: Read the file README.md
```
The agent will use the `read_file` tool to read and display the file.

```
You: Search for all Python files in this directory
```
The agent will use the `glob` tool to find all `.py` files.

```
You: /skills list
```
Shows all available skills.

```
You: Remember that I prefer using uv for Python projects
```
Adds this preference to `~/.agentao/memory/user.md`, a Markdown file you can also edit.

## Common Commands

All commands start with `/`:

- `/help` - Show help message
- `/model` - List or switch models
  - `/model` - Show current and available models
  - `/model gpt-5.4` - Switch to GPT-4o
  - `/model claude-sonnet-4-6` - Switch to Claude Sonnet
- `/clear` - Clear conversation history and this project's session summaries; long-term memory files are kept
- `/new` - Start a fresh conversation, keeping long-term memories and earlier session summaries
- `/status` - Show conversation status (includes current model)
- `/context` - Show context-window token usage (`/context limit <n>` to change it)
- `/compact` - Summarize older history now into a compact block (manual compaction)
- `/skills list` - List available skills
- `/skills` - Turn skills on or off in a checkbox picker
- `/memory` - Show the long-term memory files (`/memory clear` empties them)
- `/exit` or `/quit` - Exit the program

**Note:** Regular messages (without `/`) are sent to the AI agent.

## Example Workflows

### Working with Files
```
You: Create a new file called test.py with a hello world function
You: Read the file test.py
You: Replace the hello function with a greeting function that takes a name
```

### Web Research
```
You: Search for Python async best practices
You: Fetch the content from the first result
```

### Using Skills
```
You: Activate the pdf skill
You: Now help me merge multiple PDFs
```

### Using Commands
```
You: /model              (show current model and available models)
You: /model gpt-5.4       (switch to GPT-4o)
You: /skills list        (list all skills)
You: /memory             (show memories)
You: /status             (show status and current model)
You: /new                (fresh conversation, all memory kept)
You: /clear              (clear history and session summaries)
```

### Code Analysis
```
You: Find all TODO comments in Python files
You: Search for function definitions in the utils module
You: Use the codebase investigator to analyze the project structure
```

## Tips

1. **Be specific**: The more specific your request, the better the agent can help you.

2. **Use tools naturally**: Just ask in natural language - the agent will figure out which tools to use.

3. **Check memory**: Use the `/memory` command to see what the agent has remembered about your preferences.

4. **Activate skills**: For specialized tasks (PDFs, spreadsheets, etc.), activate the relevant skill first.

5. **Multi-turn conversations**: The agent remembers context, so you can build on previous responses.

6. **Commands vs messages**: Start with `/` for commands, anything else is sent to the AI agent.

## Troubleshooting

**Problem**: `command not found: agentao`
**Solution**: Make sure the install completed with the CLI extras: `pip install 'agentao[cli]'`; or check that your Python scripts directory is on your PATH.

**Problem**: `agentao CLI requires extra packages (missing: rich)` and exit 2
**Solution**: You installed only the embedding core. Run `pip install 'agentao[cli]'` to add the terminal UI deps.

**Problem**: API key error
**Solution**: Make sure `.env` file exists and contains a valid `OPENAI_API_KEY`.

**Problem**: Tool execution fails
**Solution**: Check file permissions and paths. Use absolute paths if relative paths don't work.

## Next Steps

- Read the full [README.md](../../README.md) for detailed documentation
- Explore the different tools available with the `/help` command
- Try activating different skills with the `/skills` command
- Ask the agent to remember your preferences, then check them with `/memory`

Enjoy using Agentao!
