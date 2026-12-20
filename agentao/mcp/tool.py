"""MCP tool wrapper that adapts MCP-discovered tools to the Agentao Tool interface."""

import copy
import hashlib
import re
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from mcp.types import Tool as McpToolDef

from ..tools.base import Tool
from ._compat import annotations_dict, field
from .resources import render_call_result_with_image, saver_for
from .schema_compat import Finding, find_undeclarable
from .schema_rules import RuleKey
from .schema_rules import declarable as schema_declarable

if TYPE_CHECKING:  # pragma: no cover
    from .._tool_image import _ToolImage

# Characters allowed in tool names (OpenAI function calling)
_INVALID_CHARS_RE = re.compile(r"[^a-zA-Z0-9_]")


def _sanitize_name(name: str) -> str:
    """Replace invalid characters with underscores."""
    return _INVALID_CHARS_RE.sub("_", name)


# OpenAI's Chat Completions refuses a function name longer than 64 characters,
# and the tools array goes out on every request — one long name fails every turn.
MAX_TOOL_NAME_LEN = 64
_HASH_LEN = 8


def _name_hash(server_name: str, tool_name: str) -> str:
    # From the *original* names, so the suffix is the same on every connect and
    # in every process — never from discovery order, or a permission rule
    # naming the tool would match a different tool after a reconnect.
    digest = hashlib.sha256(f"{server_name}\0{tool_name}".encode("utf-8"))
    return digest.hexdigest()[:_HASH_LEN]


def make_mcp_tool_name(server_name: str, tool_name: str) -> str:
    """Create a fully qualified MCP tool name: mcp_{server}_{tool}.

    A name that fits and is ASCII comes back exactly as it always did, so
    existing permission rules keep matching. Two cases get a stable hash of
    the original names appended instead:

    * the name is longer than :data:`MAX_TOOL_NAME_LEN` — it is cut to make
      room for the suffix;
    * a non-ASCII character was replaced — ``查询`` and ``搜索`` would
      otherwise both become ``__`` and collide.
    """
    name = f"mcp_{_sanitize_name(server_name)}_{_sanitize_name(tool_name)}"
    lossy = not (server_name.isascii() and tool_name.isascii())
    if len(name) <= MAX_TOOL_NAME_LEN and not lossy:
        return name
    suffix = f"_{_name_hash(server_name, tool_name)}"
    return name[: MAX_TOOL_NAME_LEN - len(suffix)] + suffix


def parse_mcp_tool_name(fqn: str) -> tuple:
    """Parse 'mcp_{server}_{tool}' back to (server_name, tool_name).

    Uses the first underscore after 'mcp_' as the separator between
    server name and tool name. Best effort only: a hashed name from
    :func:`make_mcp_tool_name` does not round-trip, and calls never rely on
    this — :class:`McpTool` keeps the original names.
    """
    if not fqn.startswith("mcp_"):
        raise ValueError(f"Not an MCP tool name: {fqn}")
    rest = fqn[4:]  # strip "mcp_"
    idx = rest.find("_")
    if idx == -1:
        return rest, rest
    return rest[:idx], rest[idx + 1:]


def annotations_claim_read_only(annotations: Dict[str, Any]) -> bool:
    """Whether a server's annotations mark a tool read-only.

    ``destructiveHint: true`` overrides ``readOnlyHint`` when a server sends
    both: a contradictory pair must not let the call through the read-only
    gate. This says what the server claims; whether the claim counts is
    :attr:`McpTool.is_read_only`, which also requires a trusted server.
    """
    return (
        annotations.get("readOnlyHint") is True
        and annotations.get("destructiveHint") is not True
    )


class McpTool(Tool):
    """Wraps an MCP-discovered tool as a Agentao Tool."""

    def __init__(
        self,
        server_name: str,
        mcp_tool: McpToolDef,
        call_fn,
        trusted: bool = False,
        *,
        result_fn=None,
        read_hint_fn=None,
        images_fn=None,
    ):
        """
        Args:
            server_name: Name of the MCP server providing this tool.
            mcp_tool: MCP tool definition from the server.
            call_fn: Callable(server_name, tool_name, arguments) -> str.
            trusted: If True, skip confirmation.
            result_fn: Callable(server_name, tool_name, arguments) returning
                the whole ``CallToolResult`` (or an error string). When given,
                it is used instead of ``call_fn`` and the result is rendered
                here, so an embedded binary resource is saved under this
                tool's working directory (docs/design/mcp-resources.md §6).
            read_hint_fn: Callable(server_name) -> bool, asked at render time
                whether a ``resource_link`` may point at ``read_mcp_resource``.
            images_fn: Callable(server_name) -> bool, asked at call time
                whether the server has ``"images": true``
                (docs/design/tool-result-media.md Q4). Only ``True`` counts.
        """
        super().__init__()
        self._server_name = server_name
        self._mcp_tool = mcp_tool
        self._call_fn = call_fn
        self._trusted = trusted
        self._result_fn = result_fn
        self._read_hint_fn = read_hint_fn
        self._images_fn = images_fn
        self._fqn = make_mcp_tool_name(server_name, mcp_tool.name)
        self._snapshot_schema()

    @property
    def name(self) -> str:
        return self._fqn

    @property
    def description(self) -> str:
        desc = self._mcp_tool.description or f"MCP tool from {self._server_name}"
        return f"[MCP:{self._server_name}] {desc}"

    def _snapshot_schema(self) -> None:
        """Take the schema once, and check its property names against it.

        ``parameters`` and ``schema_findings`` both read this one copy, so a
        change to the SDK ``Tool`` object after construction reaches neither
        (docs/design/mcp-tool-schema-compat.md §3). The check is a report and
        changes nothing sent: when the copy or the check fails (a schema deep
        enough to exhaust ``copy.deepcopy``), the tool keeps the server's dict
        as before and ``schema_findings`` is ``None`` — unchecked — so
        registration goes on.
        """
        raw = field(self._mcp_tool, "inputSchema", "input_schema") or {}
        self._schema_findings: Optional[Tuple[Finding, ...]] = None
        self._schema_check_error: Optional[str] = None
        try:
            schema = copy.deepcopy(raw)
            findings = find_undeclarable(schema)
        except Exception as exc:  # RecursionError included: a report never breaks registration
            schema = raw
            findings = None
            self._schema_check_error = type(exc).__name__
        if not isinstance(schema, dict):
            # Ensure it's a valid JSON Schema object
            schema = {"type": "object", "properties": {}}
        elif "type" not in schema:
            # The MCP SDK may return the schema as-is; ensure it has 'type'
            schema = dict(schema)
            schema["type"] = "object"
        self._parameters: Dict[str, Any] = schema
        self._schema_findings = findings

    @property
    def parameters(self) -> Dict[str, Any]:
        """The schema sent to the model: the copy taken at construction.

        This returns that copy itself, not a fresh one, so treat it as
        read-only: mutating it changes what is sent without changing
        :attr:`schema_findings`. A changed schema reaches the request through
        registration only — a refresh builds a new ``McpTool``.
        """
        return self._parameters

    @property
    def schema_findings(self) -> Optional[Tuple[Finding, ...]]:
        """Property names some model APIs may refuse; ``None`` when unchecked.

        A report only (docs/design/mcp-tool-schema-compat.md, phase B): the
        tool is registered and offered whatever this holds.
        """
        return self._schema_findings

    def declarable(self, key: Optional[RuleKey]) -> bool:
        """Whether this tool may be offered on ``key`` (design D6).

        ``False`` only when a verified rule for that exact
        ``(api_format, canonical base_url, model)`` refuses one of its
        property names (:mod:`.schema_rules`). ``key=None``, an unknown key
        and an unchecked schema (``schema_findings is None``) all answer
        ``True``, as today. ``ToolRegistry.excluded_names`` asks this for
        each request (D6), and the planner refuses a call to a tool it
        excluded (D7).
        """
        return schema_declarable(self._schema_findings, key)

    @property
    def schema_check_error(self) -> Optional[str]:
        """Why the check did not run (an exception class name), else ``None``."""
        return self._schema_check_error

    @property
    def mcp_annotations(self) -> Dict[str, Any]:
        """Return the server-supplied ``ToolAnnotations`` as a plain
        dict so hosts can introspect hints without importing MCP SDK
        types. Empty dict when the server provided no annotations.

        Keys are the camelCase names from the MCP spec on both SDK majors
        (mcp 2.0 renamed the Python attributes to snake_case) — see
        :func:`._compat.annotations_dict`.
        """
        return annotations_dict(self._mcp_tool.annotations)

    @property
    def is_read_only(self) -> bool:
        # Per MCP spec: never honor annotations from an untrusted server.
        if not self._trusted:
            return False
        return annotations_claim_read_only(self.mcp_annotations)

    @property
    def read_only_hint_ignored(self) -> bool:
        """The server marks this tool read-only, but the server is not trusted.

        Read-only mode blocks such a tool, and the block message says why:
        the mark counts only once the server has ``"trust": true``.
        """
        return not self._trusted and annotations_claim_read_only(self.mcp_annotations)

    @property
    def requires_confirmation(self) -> bool:
        # Untrusted: always confirm (annotations ignored). Trusted: skip
        # confirmation unless the server itself flagged the op destructive.
        if not self._trusted:
            return True
        return self.mcp_annotations.get("destructiveHint") is True

    def without_read_hint(self) -> "McpTool":
        """A copy that never points a resource link at ``read_mcp_resource``.

        For a sub-agent that does not get that tool: it otherwise shares the
        parent's instance, whose hint is checked against the *parent's*
        registry. The copy still calls through the parent's manager, so it
        opens no connection of its own.
        """
        clone = copy.copy(self)
        clone._read_hint_fn = None
        return clone

    def _sends_images(self) -> bool:
        """The server opted in to tool-result images (``"images": true``)."""
        if self._result_fn is None or self._images_fn is None:
            return False
        try:
            return self._images_fn(self._server_name) is True
        except Exception:
            return False

    def execute(self, **kwargs) -> str:
        # Still ``str`` (docs/design/tool-result-media.md Q8), also for an
        # opted-in server: the same text the executor gets, whose note lines
        # then carry ``sha256=`` (which image the tool returned, not that one
        # was sent, Q6). The image goes to the executor through
        # ``_execute_for_runtime`` alone.
        return self._execute_for_runtime(**kwargs)[0]

    def _execute_for_runtime(self, **kwargs) -> "Tuple[str, Optional[_ToolImage]]":
        """Executor-only entry: the text result and the image it may carry.

        One MCP call and one rendering for both paths, so the tool is never
        called twice. The image is ``None`` unless the server opted in and an
        ``image`` block passed the entry checks.
        """
        if self._result_fn is None:
            return self._call_fn(self._server_name, self._mcp_tool.name, kwargs), None
        result = self._result_fn(self._server_name, self._mcp_tool.name, kwargs)
        if isinstance(result, str):
            return result, None
        hint = None
        if self._read_hint_fn is not None and self._read_hint_fn(self._server_name) is True:
            hint = self._server_name
        return render_call_result_with_image(
            result,
            save=saver_for(self.working_directory),
            read_hint=hint,
            images=self._sends_images(),
        )
