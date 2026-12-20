"""Shared CLI help text."""

CLI_HELP_TEXT = """
# Agentao Help

**Available Commands:**
All commands start with `/`:

- `/help` - Show this help message
- `/model` - List available models or switch model
  - `/model` - Show current model and available models
  - `/model <name>` - Switch to specified model
- `/provider` - List or switch API providers
  - `/provider` - Show current provider and available providers
  - `/provider <NAME>` - Switch to provider (reads XXXX_API_KEY, XXXX_BASE_URL, XXXX_MODEL from env)
- `/clear` - Save current session, clear conversation + all memories + all session summaries, and start a new one
  - Resets permission mode to workspace-write
  - `/clear all` - Alias for `/clear` (backward compatible)
  - Any other argument is refused, and nothing is cleared
- `/new` - Save current session and start a fresh conversation
  - Preserves long-term memories and earlier session summaries (both still reach the prompt); resets permission mode to workspace-write
- Both: background agents keep running but no longer report into the conversation — check `/agents --all` once they finish
- `/status` - Show conversation status
- `/diff` - Show the repo's staged changes, unstaged changes and untracked files (read-only, no model turn; long output is cut and says so)
- `/sessions [subcommand]` - Manage saved sessions
  - `/sessions` or `/sessions list` - List saved sessions
  - `/sessions resume <id>` - Resume a saved session by id prefix
  - `/sessions clone [id]` - Save a resumable copy of this session (or a saved one, by unique id prefix) under a new id, and stay here; resume it with `/sessions resume <new id>`. Both share the working directory and project memory. Refused when 10 sessions are saved, so a copy never evicts one
  - `/sessions rename <name>` - Name the current session; the name replaces the derived title in the list and survives saves, exit and resume
  - `/sessions delete <id>` - Delete a saved session
  - `/sessions delete all` - Delete all saved sessions (requires confirmation)
- `/temperature [value|off|on]` - Show/set LLM temperature (0.0-2.0); unset by default (not sent); `off` omits a set value for models that reject it
- `/thinking [minimal|low|medium|high|off]` - Show/set thinking depth (`reasoning_effort`; on the anthropic-messages wire `output_config.effort`, levels `low|medium|high|xhigh|max`; on openai-responses `reasoning.effort`); `off` restores the provider default. No auto-recovery: a model that rejects it fails until `off`
- `/mode [read-only|workspace-write|full-access]` - Set permission mode
  - `/mode` - Show current mode
  - `/mode read-only` - Block all write & shell tools
  - `/mode workspace-write` - Allow file writes & safe shell; ask for web (default)
  - `/mode full-access` - Allow all tools without prompting
- `/goal [subcommand|<objective>]` - Long-task goal with a time/turn budget (auto-continuation)
  - `/goal <objective>` - Set a goal and drive it to completion (confirms if one is in progress)
  - `/goal <objective> --for 30m --turns 10` - Cap by active wall-clock and/or continuation turns (first to trip wins; `--turns` is NOT `max_iterations`); `--unbounded` opts out of default caps
  - `/goal` or `/goal show` - Show the current goal (status, objective, used/cap)
  - `/goal budget [--for <d>] [--turns <n>]` - Set/replace caps on the live goal (`--clear` removes caps)
  - `/goal pause` / `/goal resume` - Pause / resume (paused time is not counted; resume also revives a blocked goal)
  - `/goal edit <objective>` - Re-edit the objective (keeps status + caps)
  - `/goal clear` - Remove the goal
- `/plan` - Plan mode workflow (read-only; LLM plans, not executes)
  - `/plan` - Enter plan mode; if already on, shows current saved plan
  - `/plan show` - Display the saved plan file
  - `/plan implement` - Exit plan mode, restore prior permissions, show plan
  - `/plan clear` - Archive and clear the current plan
  - `/plan history` - List recent archived plans
- `/skills [subcommand]` - List and manage skills in the current session
  - `/skills` - Open the enable/disable checkbox picker (lists the skills when not on a terminal)
  - `/skills list` - List available and active skills
  - `/skills manage` - Checkbox picker: type to search, Space/Enter toggles, Esc closes; each change is saved at once
  - `/skills activate <name>` - Activate a skill for this session
  - `/skills deactivate <name>` - Deactivate a skill for this session
  - `/skills disable <name>` - Persistently disable a skill for this project
  - `/skills enable <name>` - Re-enable a disabled skill
  - `/skills reload` - Re-scan skill directories
- `/crystallize [subcommand]` - Draft a reusable skill from the current session
  - `/crystallize` or `/crystallize suggest` - Analyze the session and generate a skill draft
  - `/crystallize feedback <text>` - Add feedback and rewrite the current draft
  - `/crystallize revise` - Interactively enter feedback and rewrite the draft
  - `/crystallize refine` - Improve the current draft with skill-creator guidance
  - `/crystallize status` - Show current pending draft status
  - `/crystallize clear` - Clear the current pending draft
  - `/crystallize create [name]` - Save the draft to .agentao/skills/<name>/ (asks: global or project; overwrites a skill of that name) and reload
  - Recommended flow: `suggest` -> `feedback <text>` (repeatable) -> `refine` -> `create [name]`
- `/memory [subcommand] [arg]` - Manage saved memories
  - `/memory` or `/memory list` - Show all saved memories (with tag summary)
  - `/memory search <query>` - Search memories by keyword (key, value, tags)
  - `/memory tag <tag>` - Filter memories by tag
  - `/memory delete <key>` - Delete a specific memory
  - `/memory clear` - Clear all memories (requires confirmation)
  - `/memory user` / `/memory project` - Show one memory scope
  - `/memory session` - Show recent session summaries
  - `/memory status` - Show memory diagnostics
  - `/memory crystallize` - Extract review candidates from this session
  - `/memory review [approve|reject <id>]` - Review crystallized memory candidates
- `/context` - Show context window token usage and limit
  - `/context limit <n>` - Set max context tokens (default: 256,000)
- `/compact` - Summarize older history now into a compact block (manual compaction; takes no arguments)
- `/image <path>` - Attach an image to your next message (vision models)
  - `/image` - List images staged for the next message
  - `/image clear` - Discard all staged images
- `/plugins` - List plugins found on disk, with diagnostics
- `/plugins hooks` - Show the hooks this session loaded at startup, and why any were skipped
- `/trust` - Whether this project is trusted, and what it provides that is loaded or withheld
- `/trust allow` / `/trust revoke` - Trust the project (MCP servers, plugins, ACP servers, skills), or forget the decision
- `/permission` - Show active permission rules, where the mode came from, and policy sources
- `/mcp [subcommand]` - Manage MCP servers
  - `/mcp` or `/mcp list` - List MCP servers with status and tools
  - `/mcp verbose [server]` - Per server: command or URL (secrets masked by rule), env/header names, sign-in state, tools (and any a tool filter hid), resources, templates and skills
  - `/mcp add [--http|--sse] <name> <command|url>` - Add an MCP server (a URL defaults to Streamable HTTP; `--sse` for legacy SSE)
  - `/mcp remove <name>` - Remove an MCP server
  - `/mcp login <name> [--no-browser]` - Authorize an OAuth MCP server in the browser (or paste the redirect URL with `--no-browser`); `agentao mcp login <name>` does the same from a shell
  - `/mcp logout <name>` - Delete an MCP server's stored OAuth credential
  - `/mcp reconnect <name>` - Reconnect one MCP server (e.g. it failed at startup and has since recovered); with `"refresh_tools": true` its tools load in this session, otherwise restart to load them
  - `/mcp resources [server]` - List the resources and resource templates MCP servers expose (no model turn)
- `/sandbox [subcommand]` - Control macOS sandbox-exec for shell commands (macOS only)
  - `/sandbox` or `/sandbox status` - Show current sandbox state
  - `/sandbox on` / `/sandbox off` - Toggle for this session
  - `/sandbox profile <name>` - Switch to a built-in or user profile
  - `/sandbox profiles` - List available profiles
- `/acp [subcommand]` - Manage ACP servers
  - `/acp` or `/acp list` - List ACP servers with state
  - `/acp start/stop/restart <name>` - Control server lifecycle
  - `/acp send <name> <message>` - Send a prompt (permission/input handled inline)
  - `/acp cancel <name>` - Cancel active turn
  - `/acp status <name>` - Detailed server status
  - `/acp logs <name> [lines]` - View server stderr
  - `/acp login <name> [method-id]` - Run the server's terminal login, then restart and reconnect
  - `/acp registry search <keyword>` - Search the official ACP Registry
  - `/acp registry add <id> [name]` - Add a Registry agent (npx/uvx) to .agentao/acp.json
- `/replay [subcommand]` - Persistent replay recording: toggle, list, inspect, prune, delete
  - `/replay` or `/replay list` - List replay instances (with recording status)
  - `/replay on` / `/replay off` - Toggle recording (saved for this project in `~/.agentao/project_settings.json`)
  - `/replay show <id>` - Render events in sequence order
  - `/replay tail <id> [n]` - Show last n events (default 20)
  - `/replay prune` - Delete replays beyond `replay.max_instances`
  - `/replay delete <id>` - Delete a single replay file by id (prefix match)
  - `/replay delete all` - Delete all replay files (requires confirmation; skips the active one)
- `/copy` - Copy the last assistant response (Markdown) to clipboard
- `/export <path> [--session <id>] [--tools] [--force]` - Save the conversation (or a saved session by id prefix) as a Markdown file; user and assistant messages only unless `--tools`; an existing file needs `--force`
- `/markdown` - Toggle Markdown rendering ON/OFF (default: ON)
- `/agent [subcommand]` - List or run sub-agents
  - `/agent` or `/agent list` - List available sub-agents
  - `/agent <name> <task>` - Run a sub-agent in the foreground
  - `/agent bg <name> <task>` - Run a sub-agent in the background
  - `/agent status [id|--all]` - Show this conversation's background agents (`--all`: earlier ones too), or one agent's result
  - `/agent dashboard [--all]` - Show a live background-agent dashboard (`--all`: earlier ones too)
  - `/agent cancel <id>` - Cancel a background agent
  - `/agent delete <id>` - Delete a background-agent record
- `/agents [--all]` - Alias for `/agent dashboard`
- `/todos` - Show the current task list
- `/tools [name]` - List registered tools or show one tool's schema
- `/exit` or `/quit` - Exit the program

**Available Tools:**
The agent has access to the following tools:
- `read_file` - Read file contents with line numbers (supports offset/limit)
- `write_file` - Write/append content to files
- `replace` - Edit files by replacing text (supports replace_all)
- `list_directory` - List directory contents
- `glob` - Find files matching patterns
- `search_file_content` - Search text in files
- `run_shell_command` - Execute shell commands
- `web_fetch` - Fetch web content
- `web_search` - Search the web
- `save_memory` - Save important information
- `activate_skill` - Activate skills
- `ask_user` - Ask the user for clarification
- `todo_write` - Track current task state

**Skills:**
Type `/skills list` to see available skills, `/skills` to turn them on or off, or ask the agent to activate a specific skill.

**Examples:**
- "Read the file main.py"
- "Search for function definitions in Python files"
- "Fetch content from https://example.com"
- "Activate the pdf skill to help me work with PDF files"

**Note:** Regular messages (without `/`) are sent to the AI agent.
"""
