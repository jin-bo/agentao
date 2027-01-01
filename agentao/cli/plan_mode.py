"""Plan mode in the CLI: is it on, enter it, leave it.

The permission engine is the only state: planning means its ``active_mode`` is
PLAN, whoever switched it (``/plan``, or a host's ``set_permission_mode``).
``cli.current_mode`` stays the mode to go back to, and
``cli._plan_held_grant`` says whether the "2 = allow all" grant goes on after
it. Neither says whether plan mode is on.
Design: ``docs/design/plan-mode-retirement.md`` §4.1.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..permissions import PermissionMode, _saved_permission_mode, is_plan_mode

if TYPE_CHECKING:
    from .app import AgentaoCLI


def in_plan_mode(cli: AgentaoCLI) -> bool:
    """Whether this session is planning, read from the permission engine."""
    return is_plan_mode(getattr(cli, "permission_engine", None))


def active_mode(cli: AgentaoCLI) -> PermissionMode:
    """The mode in force, read from the permission engine.

    What the user is shown. ``cli.current_mode`` is the mode to go back to,
    and a host can move the engine without it.
    """
    mode = getattr(getattr(cli, "permission_engine", None), "active_mode", None)
    return mode if isinstance(mode, PermissionMode) else cli.current_mode


def enter_plan_mode(cli: AgentaoCLI) -> None:
    """Switch to the PLAN preset; hold a live grant until plan mode ends.

    Not ``_apply_mode``: plan mode is never saved to the project settings.
    """
    from ..runtime.permission_mode import apply_permission_mode

    mode = mode_to_restore(cli)
    cli._plan_held_grant = cli.allow_all_tools is True
    cli.allow_all_tools = False
    cli.current_mode = mode
    cli.readonly_mode = False
    apply_permission_mode(cli.agent, PermissionMode.PLAN, cause="cli-plan")


def leave_plan_mode(cli: AgentaoCLI) -> PermissionMode:
    """Restore the session's own mode, and a held grant; return the mode.

    A grant still live here was not held by ``/plan`` (a host switched the
    engine to PLAN), and it ends.
    """
    restored = mode_to_restore(cli)
    held = getattr(cli, "_plan_held_grant", False) is True
    # Its own cause: this is not a ``/mode`` switch, and ``/permission`` says
    # where the mode came from. It also drops the grant, put back below.
    cli._apply_mode(restored, cause="cli-plan-exit")
    if held:
        cli.allow_all_tools = True
        # What ``/sessions resume`` restores when it ends the grant.
        cli._pre_grant_mode = restored
    return restored


def mode_to_restore(cli: AgentaoCLI) -> PermissionMode:
    """The session's mode without a live grant's full access. Never PLAN.

    Not the saved mode: another session of the project may have saved a wider
    one since.
    """
    mode = cli.current_mode
    if mode is PermissionMode.FULL_ACCESS and cli.allow_all_tools is True:
        # Full access here is the grant itself, not a mode to restore or save.
        # The same mode ``/sessions resume`` restores (#676).
        try:
            mode = cli._mode_before_grant()
        except Exception:
            # A raise must not keep the session in plan mode.
            mode, _ = _saved_permission_mode(cli._load_settings())
    return PermissionMode.WORKSPACE_WRITE if mode is PermissionMode.PLAN else mode
