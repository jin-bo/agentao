"""Which registered tools the model may use on the current endpoint.

Phase C of ``docs/design/mcp-tool-schema-compat.md`` (D3, D6, D7; §9 R2, R4).
An MCP tool with a property name a verified rule says the endpoint refuses is
**excluded**: left out of the request's ``tools`` array, and refused when the
model calls it anyway. It stays registered, so another key offers it again.

One :class:`ToolAvailability` answers for one model response: the chat loop
takes one before each request, builds the request's ``tools`` from it, and
hands the same one to history normalization and to the planner, so the three
cannot disagree about a tool (R4).

The key is the request's **actual** target (R2): the canonical ``base_url``,
and the model ``extra_body`` names when it names one. Anything that cannot be
established gives no key, and no key excludes nothing: today's behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, AbstractSet, Any, FrozenSet, Iterable, Optional, Set, Tuple

from ..llm._base_url import canonical_base_url

if TYPE_CHECKING:  # pragma: no cover - import-time only
    from ..mcp.schema_rules import RuleKey


@dataclass(frozen=True)
class ToolAvailability:
    """The excluded tool names for one key, and why there may be none.

    ``host_tools`` is ``True`` when ``extra_body`` carries its own ``tools``:
    the filtered array is replaced on the wire, so nothing is excluded and the
    runtime makes no claim about what is offered.
    """

    key: "Optional[RuleKey]" = None
    excluded: FrozenSet[str] = frozenset()
    host_tools: bool = False

    def is_excluded(self, name: str) -> bool:
        return name in self.excluded

    def offered(self, names: Iterable[str]) -> Set[str]:
        """``names`` less the excluded ones."""
        return {n for n in names if n not in self.excluded}


#: Nothing excluded: no key, or no rule for it.
OFFER_ALL = ToolAvailability()


def host_supplies_tools(llm: Any) -> bool:
    """Whether ``llm.extra_body`` has a ``tools`` key, whatever its value."""
    extra = getattr(llm, "extra_body", None)
    return isinstance(extra, dict) and "tools" in extra


def effective_rule_key(llm: Any) -> "Optional[RuleKey]":
    """``(api_format, canonical base_url, model)`` the request goes to, or ``None``.

    ``model`` is what the request actually names (§9 R2):

    * no ``model`` key in ``extra_body``: ``llm.model``;
    * a ``model`` key holding a string: that string, since the SDK merges
      ``extra_body`` into the body last-wins;
    * a ``model`` key holding anything else (``None``, a number): unknown.

    ``None`` too when ``extra_body`` is not a dict, when a part is not a
    string, when the ``base_url`` has no canonical form (D3), or when
    ``extra_body`` supplies ``tools``.
    """
    api_format = getattr(llm, "api_format", None)
    base_url = getattr(llm, "base_url", None)
    model = getattr(llm, "model", None)
    extra = getattr(llm, "extra_body", None)
    if extra is None:
        extra = {}
    if not isinstance(extra, dict) or "tools" in extra:
        return None
    if "model" in extra:
        model = extra["model"]
    if not (isinstance(api_format, str) and isinstance(model, str) and model):
        return None
    canonical = canonical_base_url(api_format, base_url)
    if canonical is None:
        return None
    return (api_format, canonical, model)


def compute_availability(registry: Any, llm: Any) -> ToolAvailability:
    """The availability for ``llm``'s current target over ``registry``."""
    if host_supplies_tools(llm):
        return ToolAvailability(host_tools=True)
    key = effective_rule_key(llm)
    if key is None:
        return OFFER_ALL
    excluded = registry.excluded_names(key)
    if not isinstance(excluded, frozenset):
        return ToolAvailability(key=key)
    return ToolAvailability(key=key, excluded=excluded)


def as_availability(value: Any) -> ToolAvailability:
    """``value`` when it is a :class:`ToolAvailability`, else :data:`OFFER_ALL`.

    The type is checked, never an attribute: a stand-in agent answers any
    attribute, and a mock's ``excluded`` would claim to hold every name.
    """
    return value if isinstance(value, ToolAvailability) else OFFER_ALL


def exclusion_change(
    before: AbstractSet[str],
    after: AbstractSet[str],
    registered: AbstractSet[str],
) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """``(left, back)``: tools newly excluded, and tools offered again.

    A tool is **back** only if it was excluded, is not now, and is **still
    registered** (§9 R5): an MCP refresh can unregister a tool its server
    dropped, and a plain difference of the two sets would announce that tool
    as available again.
    """
    left = frozenset(after) - frozenset(before)
    back = frozenset(
        name for name in frozenset(before) - frozenset(after) if name in registered
    )
    return left, back


def not_offered_message(name: str) -> str:
    """The tool result for a call to an excluded tool (D7, D8)."""
    return (
        f"Tool '{name}' is not offered on this endpoint: the current model API "
        "refuses a property name in its input schema, so it is not available "
        "here at all. Use another tool; /mcp verbose says which name."
    )
