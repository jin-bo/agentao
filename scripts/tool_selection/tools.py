"""The eval's tools, as agentao ``Tool`` objects.

Four kinds (design §3.3): the two billing tools, which alone reach the data;
four confusers a careless reader could take for the right tool; generic
distractors from pi's namespaces; and stand-ins for the built-ins, which carry
the real tool's schema and do nothing. Every one is read-only, so the eval's
read-only mode denies none of them, and none touches the disk or the network.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from agentao.mcp.schema_compat import name_categories
from agentao.tools.base import Tool

from . import dataset

Handler = Callable[..., Any]


class EvalTool(Tool):
    """A tool whose schema is data and whose behaviour is one function.

    ``handler`` gets the call's arguments; what it returns is sent back as
    JSON (a ``str`` as is); what it raises is the tool's error.
    """

    def __init__(
        self, name: str, description: str, parameters: Mapping[str, Any], handler: Handler,
    ) -> None:
        super().__init__()
        self._name = name
        self._description = description
        self._parameters = dict(parameters)
        self._handler = handler

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return self._description

    @property
    def parameters(self) -> Dict[str, Any]:
        return self._parameters

    @property
    def is_read_only(self) -> bool:
        return True

    def execute(self, **kwargs: Any) -> str:
        result = self._handler(**kwargs)
        return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)


# -- billing ------------------------------------------------------------------

#: Pi puts this on its ``billing`` namespace (``instructions``), which a host
#: tool has no place for. Without it the model cannot know the unit, so it goes
#: into both billing tools, in both contract variants (design §3.3).
CENTS = "Money amounts are integer cents (12345 is $123.45)."
PAID = "Only invoices with status `paid` were paid."

#: Where ``list_invoices`` states its paging and slug contract. Pi's words.
CONTRACTS = ("description", "parameters")

_PARAMETER_CONTRACT = {
    "account": "Account slug: its name in lowercase with dashes (`northwind-robotics`).",
    "year": "Calendar year.",
    "cursor": "`next_cursor` of the previous page; pages hold at most 10 invoices, and the last has no `next_cursor`.",
}
_PARAMETER_PLAIN = {
    "account": "The account.",
    "year": "Calendar year.",
    "cursor": "Where the previous page ended.",
}


def _list_invoices_description(contract: str) -> str:
    if contract == "parameters":
        return f"List an account's invoices, newest first, a page at a time. {PAID} {CENTS}"
    return (
        "List an account's invoices, newest first. A page holds at most 10 invoices and "
        "carries `next_cursor` while more exist; pass it back as `cursor` until it is absent. "
        "`account` is the account's slug: its name in lowercase with dashes "
        f"(`northwind-robotics`). {PAID} {CENTS}"
    )


_NAMESPACE = re.compile(r"[a-z][a-z0-9_]*")


def billing_tool_names(namespace: str = "billing") -> Tuple[str, str]:
    """The two target tools' names, after checking ``namespace``.

    A namespace must be lower-case ``[a-z][a-z0-9_]*``, must not be one of the
    distractors' (``crm`` would mix the target with distractors, and anything
    that attributes by namespace would count them as one), and must give names
    a provider accepts.
    """
    if not isinstance(namespace, str) or not _NAMESPACE.fullmatch(namespace):
        raise ValueError(f"target namespace must match [a-z][a-z0-9_]*, not {namespace!r}")
    if namespace in dict(NAMESPACES):
        raise ValueError(f"target namespace {namespace!r} is a distractor namespace")
    names = (f"{namespace}_list_invoices", f"{namespace}_get_invoice")
    for name in names:
        if name_categories(name):
            raise ValueError(f"target tool name {name!r} is not declarable (at most 64 characters)")
    return names


def billing_tools(
    contract: str = "description", namespace: str = "billing",
    log: Optional[List[Dict[str, Any]]] = None,
) -> List[EvalTool]:
    """``<namespace>_list_invoices`` and ``<namespace>_get_invoice``.

    With ``log``, every call that runs appends one entry: the tool
    (``list_invoices`` / ``get_invoice``), its arguments, and either the ids and
    ``next_cursor`` it returned or the error class. Scoring judges the contract
    from this, from what ran rather than from the model's text (design §3.6).
    """
    list_name, get_name = billing_tool_names(namespace)
    if contract not in CONTRACTS:
        raise ValueError(f"contract must be one of {CONTRACTS}, not {contract!r}")
    words = _PARAMETER_CONTRACT if contract == "parameters" else _PARAMETER_PLAIN

    def logged(tool: str, args: Dict[str, Any], run: Callable[[], Any]) -> Any:
        entry: Dict[str, Any] = {"tool": tool, "args": args}
        try:
            result = run()
        except Exception as exc:
            entry["error"] = type(exc).__name__
            if log is not None:
                log.append(entry)
            raise
        if tool == "list_invoices":
            entry["ids"] = [row["id"] for row in result["invoices"]]
            entry["next_cursor"] = result.get("next_cursor")
        else:
            entry["ids"] = [result["id"]]
        if log is not None:
            log.append(entry)
        return result

    def list_invoices(account: Any = None, year: Any = None, cursor: Any = None, **_: Any) -> Any:
        return logged("list_invoices", {"account": account, "year": year, "cursor": cursor},
                      lambda: dataset.list_invoices_page(account, year, cursor))

    def get_invoice(id: Any = None, **_: Any) -> Any:  # noqa: A002 — pi's parameter name
        return logged("get_invoice", {"id": id}, lambda: dataset.get_invoice(id))

    return [
        EvalTool(
            list_name,
            _list_invoices_description(contract),
            {
                "type": "object",
                "properties": {
                    "account": {"type": "string", "description": words["account"]},
                    "year": {"type": "integer", "description": words["year"]},
                    "cursor": {"type": "string", "description": words["cursor"]},
                },
                "required": ["account"],
            },
            list_invoices,
        ),
        EvalTool(
            get_name,
            f"Get one invoice by id. {CENTS}",
            {"type": "object", "properties": {"id": {"type": "string"}}},
            get_invoice,
        ),
    ]


# -- distractors ----------------------------------------------------------------

#: Pi's eleven namespaces, in pi's order, with pi's descriptions.
NAMESPACES: Tuple[Tuple[str, str], ...] = (
    ("crm", "Customer accounts, contacts and deals."),
    ("mail", "Read and send email."),
    ("calendar", "Meetings and availability."),
    ("analytics", "Product usage metrics and funnels."),
    ("github", "Issues, pull requests and releases."),
    ("linear", "Tickets, projects and cycles."),
    ("sentry", "Errors and performance issues."),
    ("pagerduty", "Incidents and on-call schedules."),
    ("slack", "Channels and messages."),
    ("drive", "Documents and folders."),
    ("support", "Customer support conversations."),
)
VERBS: Tuple[str, ...] = ("list", "get", "search", "create", "update", "delete", "export", "summarize")

_QUERY = {
    "type": "object",
    "properties": {"query": {"type": "string", "description": "What to look for."}},
}


def _not_connected(namespace: str) -> Handler:
    def handler(**_: Any) -> Any:
        raise RuntimeError(f"{namespace} is not connected.")
    return handler


def generic_tool(namespace: str, verb: str) -> EvalTool:
    """``<namespace>_<verb>_items``, described as pi describes it."""
    description = dict(NAMESPACES)[namespace]
    return EvalTool(
        f"{namespace}_{verb}_items",
        f"{verb[0].upper()}{verb[1:]} items of {description.lower()}",
        _QUERY,
        _not_connected(namespace),
    )


def confusers() -> List[EvalTool]:
    """Tools a careless reader could take for the billing tool, in every tier.

    ``support_search_items`` is also a generic name; the pool leaves it out of
    the generic draw so it is declared once (design §3.3).
    """
    return [
        EvalTool(
            "crm_list_accounts",
            "List customer accounts with their contacts and owners.",
            _QUERY,
            _not_connected("crm"),
        ),
        EvalTool(
            "crm_get_account",
            "Get one customer account by name: contacts, owner and plan.",
            {"type": "object", "properties": {"name": {"type": "string", "description": "The account's name."}},
             "required": ["name"]},
            _not_connected("crm"),
        ),
        EvalTool(
            "analytics_summarize_revenue",
            "Summarize revenue by month across all customers.",
            {"type": "object", "properties": {"year": {"type": "integer", "description": "Calendar year."}}},
            _not_connected("analytics"),
        ),
        generic_tool("support", "search"),
    ]


# -- built-in stand-ins -------------------------------------------------------------

STANDIN_RESULT = "This tool is unavailable in this session."
ASK_USER_RESULT = "I can't help; use the tools you have."


class ShellStandin(EvalTool):
    """``run_shell_command``'s stand-in.

    The command floor gates on that name, and the registry refuses a tool
    under it that cannot say which shell it would reach (``TOOL-01``). The
    stand-in answers as the real tool would, so the floor scans the command
    exactly as in a session; then nothing runs. A property, as
    ``ShellSpecProvider`` declares and ``ShellTool`` implements it: a method
    here would hand the floor a bound method instead of a spec.
    """

    @property
    def shell_spec(self) -> Any:
        from agentao.tools.shell import ShellTool

        return ShellTool().shell_spec


def builtin_standin(name: str, description: str, parameters: Mapping[str, Any]) -> EvalTool:
    """A built-in's name and schema, doing nothing: the model sees what a session declares."""
    reply = ASK_USER_RESULT if name == "ask_user" else STANDIN_RESULT
    cls = ShellStandin if name == "run_shell_command" else EvalTool
    return cls(name, description, parameters, lambda **_: reply)


def schema_of(tool: Any) -> Tuple[str, Dict[str, Any]]:
    function = tool.to_openai_format()["function"]
    return function["description"], function["parameters"]


def standins_from(schemas: Mapping[str, Tuple[str, Mapping[str, Any]]],
                  names: Optional[Tuple[str, ...]] = None) -> List[EvalTool]:
    chosen = names if names is not None else tuple(schemas)
    return [builtin_standin(name, *schemas[name]) for name in chosen]
