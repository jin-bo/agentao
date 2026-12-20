"""Which tools a tier declares (design §3.3).

Four layers, and a tier is exactly 20, 50 or 90 tools:

====================  ==  ==  ==
layer                 S   M   L
====================  ==  ==  ==
built-in stand-ins    11  11  11
billing                2   2   2
confusers              4   4   4
generic distractors    3  33  73
====================  ==  ==  ==

The generic pool is pi's 11 namespaces x 8 verbs, verb-major (every
namespace's ``list``, then every ``get``, ...), less any name already declared
(``support_search_items`` is a confuser): 87 names. A tier takes the first
*k*, so ``S ⊂ M ⊂ L`` and a tool common to two tiers is the same tool. A seed
shuffles the pool instead, for a replication with other distractors.
"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import tools as T

#: The built-ins every tier declares, fixed so the list does not depend on the
#: machine: ``web_fetch`` needs the ``[web]`` extra and ``web_search`` a key,
#: so both are left out, with the background-agent tools (design §3.3).
BUILTIN_NAMES: Tuple[str, ...] = (
    "activate_skill", "ask_user", "glob", "list_directory", "read_file", "replace",
    "run_shell_command", "save_memory", "search_file_content", "todo_write", "write_file",
)

TIER_SIZES: Dict[str, int] = {"S": 20, "M": 50, "L": 90}


def generic_names(reserved: Sequence[str] = (), seed: Optional[int] = None) -> List[Tuple[str, str]]:
    """The generic pool as ``(namespace, verb)`` pairs, in draw order."""
    taken = set(reserved)
    pool = [
        (namespace, verb)
        for verb in T.VERBS
        for namespace, _ in T.NAMESPACES
        if f"{namespace}_{verb}_items" not in taken
    ]
    if seed is not None:
        random.Random(seed).shuffle(pool)
    return pool


def tier_tools(
    tier: str,
    builtin_schemas: Mapping[str, Tuple[str, Mapping[str, Any]]],
    *,
    contract: str = "description",
    target_namespace: str = "billing",
    pool_seed: Optional[int] = None,
    log: Optional[List[Dict[str, Any]]] = None,
) -> List[T.EvalTool]:
    """Exactly ``TIER_SIZES[tier]`` tools, with unique names; ``log`` goes to the billing tools."""
    fixed = [
        *T.standins_from(builtin_schemas, BUILTIN_NAMES),
        *T.billing_tools(contract, target_namespace, log),
        *T.confusers(),
    ]
    count = TIER_SIZES[tier] - len(fixed)
    pool = generic_names([tool.name for tool in fixed], pool_seed)
    if count > len(pool):
        raise ValueError(f"tier {tier} needs {count} generic tools, the pool has {len(pool)}")
    chosen = [*fixed, *(T.generic_tool(ns, verb) for ns, verb in pool[:count])]
    names = [tool.name for tool in chosen]
    if len(names) != TIER_SIZES[tier] or len(set(names)) != len(names):
        raise AssertionError(f"tier {tier}: {len(names)} tools, {len(set(names))} distinct")
    return chosen
