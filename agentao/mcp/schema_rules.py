"""Verified rules: where an endpoint refuses a kind of property name.

Phase C of ``docs/design/mcp-tool-schema-compat.md`` (D6, §9 R3). Each
:class:`SchemaRule` records one result of the probe
(``scripts/probe_tool_schema_compat.py``) for one exact key, and names the
§6 row it rests on; ``tests/test_mcp_schema_rules.py`` reads that row and
fails when the two disagree. A rule is never inferred: not from the pattern a
refusal quotes, not for a character, a model or an endpoint nobody probed
(D2, D3).

This module only answers "does this tool have a name the endpoint refuses?".
``ToolRegistry.excluded_names`` asks it through ``McpTool.declarable``, and
``agentao/runtime/tool_availability.py`` turns the answer into what a request
offers (D6) and what a call may run (D7).

Stdlib only; nothing here imports the runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Tuple

from .schema_compat import EMPTY, NON_ASCII, OTHER_CHAR, TOO_DEEP, TOO_LONG, Finding

#: ``(api_format, canonical base_url, model)``: the model the request actually
#: names, and the ``base_url`` as ``llm._base_url.canonical_base_url`` gives it
#: (D3). A caller that cannot establish one of the three has no key.
RuleKey = Tuple[str, str, str]

#: The name sits directly in the root's ``properties``: ``("properties", name)``.
TOP_LEVEL_ONLY = "top_level"
#: That, or one object down: ``("properties", x, "properties", name)``. The
#: two structures the probe sends (§5); nothing deeper is covered.
TWO_STRUCTURES = "two_structures"

#: The categories a rule can name. ``too_deep`` is not one: it is about the
#: walk, not a name.
RULE_CATEGORIES = frozenset({OTHER_CHAR, NON_ASCII, TOO_LONG, EMPTY})
SCOPES = frozenset({TOP_LEVEL_ONLY, TWO_STRUCTURES})


@dataclass(frozen=True)
class SchemaRule:
    """One verified refusal.

    ``chars`` is the one character this rule covers for :data:`OTHER_CHAR`
    (each character is decided on its own, D2), else empty. ``evidence`` is
    the date of the §6 row the rule rests on; that row also holds the key.
    """

    api_format: str
    base_url: str
    model: str
    category: str
    chars: Tuple[str, ...]
    scope: str
    evidence: str

    def __post_init__(self) -> None:
        if self.category not in RULE_CATEGORIES:
            raise ValueError(f"unknown rule category: {self.category!r}")
        if self.scope not in SCOPES:
            raise ValueError(f"unknown rule scope: {self.scope!r}")
        if self.category == OTHER_CHAR:
            if len(self.chars) != 1 or len(self.chars[0]) != 1:
                raise ValueError("an other_char rule covers exactly one character")
        elif self.chars:
            raise ValueError(f"a {self.category} rule covers no characters")

    @property
    def key(self) -> RuleKey:
        return (self.api_format, self.base_url, self.model)

    def matches(self, finding: Finding) -> bool:
        """Whether ``finding`` is a name this rule says the endpoint refuses.

        The same category; for :data:`OTHER_CHAR`, the rule's character among
        the finding's (a name with ``$`` is refused for the ``$``, whatever
        else it holds); and a path of the rule's shape. A finding under
        ``$defs``, ``items``, a combinator or deeper than the scope never
        matches: nobody probed those places.
        """
        if finding.category != self.category:
            return False
        if self.category == OTHER_CHAR and self.chars[0] not in finding.chars:
            return False
        return _in_scope(finding.path, self.scope)


def _in_scope(path: Tuple[str, ...], scope: str) -> bool:
    if len(path) == 2:
        return path[0] == "properties"
    if len(path) == 4 and scope == TWO_STRUCTURES:
        return path[0] == "properties" and path[2] == "properties"
    return False


_ANTHROPIC = ("anthropic-messages", "https://api.anthropic.com", "claude-sonnet-5-5")

#: The characters run 3 (§6, ``--sweep-other-char``, 2026-12-13) probed besides
#: ``$`` and ``<``: every other printable ASCII character outside
#: ``[A-Za-z0-9_.-]``. Each backs its own rule (D2).
_RUN_3_CHARS = " !\"#%&'()*+,/:;=>?@[\\]^`{|}~"

#: Every verified rule, all top level only: refused directly in
#: ``properties``, accepted in ``properties.filter.properties``. Run 2 (§6,
#: 2026-12-13) backs five; run 3, the same day, backs one per character.
RULES: Tuple[SchemaRule, ...] = (
    SchemaRule(*_ANTHROPIC, OTHER_CHAR, ("$",), TOP_LEVEL_ONLY, "2026-12-13"),
    SchemaRule(*_ANTHROPIC, OTHER_CHAR, ("<",), TOP_LEVEL_ONLY, "2026-12-13"),
    SchemaRule(*_ANTHROPIC, NON_ASCII, (), TOP_LEVEL_ONLY, "2026-12-13"),
    SchemaRule(*_ANTHROPIC, TOO_LONG, (), TOP_LEVEL_ONLY, "2026-12-13"),
    SchemaRule(*_ANTHROPIC, EMPTY, (), TOP_LEVEL_ONLY, "2026-12-13"),
    *(
        SchemaRule(*_ANTHROPIC, OTHER_CHAR, (c,), TOP_LEVEL_ONLY, "2026-12-13")
        for c in _RUN_3_CHARS
    ),
)


def _table(rules: Optional[Iterable[SchemaRule]]) -> Iterable[SchemaRule]:
    """``rules``, or :data:`RULES` as it stands now (read at call time)."""
    return RULES if rules is None else rules


def _is_key(key: object) -> bool:
    return (
        isinstance(key, tuple)
        and len(key) == 3
        and all(isinstance(part, str) for part in key)
    )


def refusing_rule(
    findings: Optional[Iterable[Finding]],
    key: Optional[RuleKey],
    rules: Optional[Iterable[SchemaRule]] = None,
) -> Optional[Tuple[Finding, SchemaRule]]:
    """The first finding a rule for ``key`` refuses, with that rule; else ``None``.

    ``None`` when there is no key (``key=None``, or anything that is not three
    strings: the target is unknown, D3), when the check did not run
    (``findings is None``), or when no finding matches. One matching finding is
    enough, whatever the tool's other findings say (§9 R5).
    """
    if findings is None or not _is_key(key):
        return None
    for_key = [rule for rule in _table(rules) if rule.key == key]
    if not for_key:
        return None
    for finding in findings:
        for rule in for_key:
            if rule.matches(finding):
                return finding, rule
    return None


def declarable(
    findings: Optional[Iterable[Finding]],
    key: Optional[RuleKey],
    rules: Optional[Iterable[SchemaRule]] = None,
) -> bool:
    """Whether a tool with ``findings`` may be offered on ``key``.

    ``True`` unless a verified rule for that exact key refuses one of its
    names (:func:`refusing_rule`). Every unknown answers ``True``: today's
    behaviour, where the tool is offered.
    """
    return refusing_rule(findings, key, rules) is None


#: What a verified rule says about one finding on a key with rules (§9 R5).
REFUSED = "refused on this endpoint"
ACCEPTED = "accepted on this endpoint"
UNVERIFIED = "not verified on this endpoint"


def rules_for(key: Optional[RuleKey], rules: Optional[Iterable[SchemaRule]] = None) -> Tuple[SchemaRule, ...]:
    """The rules recorded for exactly ``key``; none for no key or a malformed one."""
    if not _is_key(key):
        return ()
    return tuple(rule for rule in _table(rules) if rule.key == key)


def finding_status(
    finding: Finding,
    key: Optional[RuleKey],
    rules: Optional[Iterable[SchemaRule]] = None,
) -> Optional[str]:
    """:data:`REFUSED`, :data:`ACCEPTED` or :data:`UNVERIFIED`; ``None`` without rules.

    Read by the same path shapes as the filter (design §9 R5):

    * **refused** — a rule for ``key`` matches the finding (:meth:`SchemaRule.matches`);
    * **accepted** — the finding sits one object down,
      ``("properties", x, "properties", name)``, and a ``top_level`` rule for
      its category covers it (for ``other_char``, every one of its
      characters): the probe sent that shape and the endpoint took it;
    * **not verified** — anything else: a deeper chain, ``$defs``, ``items``,
      a combinator, or a category or character nobody probed. Phase B's
      ``nested`` label is wider than the one shape probed, so it never means
      accepted on its own.

    ``None`` when ``key`` has no rules (the report stays phase B's), and for a
    ``too_deep`` finding, which is about the walk, not a name.
    """
    for_key = rules_for(key, rules)
    if not for_key or finding.category == TOO_DEEP:
        return None
    if any(rule.matches(finding) for rule in for_key):
        return REFUSED
    path = finding.path
    if len(path) == 4 and path[0] == "properties" and path[2] == "properties":
        top_only = [
            rule for rule in for_key
            if rule.category == finding.category and rule.scope == TOP_LEVEL_ONLY
        ]
        if finding.category == OTHER_CHAR:
            covered = {rule.chars[0] for rule in top_only}
            if finding.chars and set(finding.chars) <= covered:
                return ACCEPTED
        elif top_only:
            return ACCEPTED
    return UNVERIFIED
