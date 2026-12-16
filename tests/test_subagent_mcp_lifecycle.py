"""A sub-agent is closed on every exit path and launches no MCP server (#239).

Every sub-agent is a fresh ``Agentao`` built by
``AgentToolWrapper._build_sub_agent`` (``agents/tools/_wrapper.py``). Building one
used to read ``mcp.json`` and launch every server again, and nothing closed it,
so each spawn left a stdio server running until the parent process exited. A
sub-agent now has no MCP source of its own: it calls the parent's MCP tools over
the parent's connection (``tests/test_subagent_tool_registry.py``). It is still
closed on every exit path, because it holds resources of its own.

The parent's server is a real subprocess (``tests/support/stdio_mcp_server.py``)
configured in the project ``mcp.json``, which the parent reads. A launch by the
sub-agent would leave a second ``started-*`` marker, and a close that reached
the parent's connection would leave an ``eof-*`` marker.

A background run closes the sub-agent only after its outcome is published.
Those tests hold the sub-agent's close open, check that the outcome is already
visible, then release it.
"""

from __future__ import annotations

import json
import logging
import threading
import time

import pytest

from agentao.agent import Agentao
from agentao.agents.bg_store import BackgroundTaskStore
from agentao.cancellation import CancellationToken
from agentao.permissions import PermissionEngine

from tests.support.stdio_mcp_server import started, stdio_server


def _trusted(root):
    """A session-only grant for ``root``: the project's MCP servers load (and
    no trust record is written)."""
    from agentao.trust import decide

    return decide(root, mode="trusted")


pytestmark = pytest.mark.usefixtures("isolated_home", "isolated_skill_dirs")


@pytest.fixture
def marks(tmp_path):
    config, marks = stdio_server(tmp_path)
    (tmp_path / ".agentao").mkdir()
    (tmp_path / ".agentao" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"probe": config}})
    )
    return marks


def _eventually(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.05)
    return predicate()


def _assert_only_the_parents_server_ran(marks, parent):
    assert len(started(marks)) == 1, "the sub-agent launched an MCP server of its own"
    # A wrongly closed parent server writes its marker a moment later, not at
    # once, so a single look straight after the run would miss it.
    assert not _eventually(lambda: any(marks.glob("eof-*")), timeout=0.5)
    assert [s["status"] for s in parent.mcp_manager.get_server_status()] == ["connected"]


def _is_sub_agent(agent):
    return agent._drains_background_notifications is False


def _count_sub_agent_closes(monkeypatch):
    closed = []
    real_close = Agentao.close

    def close(self):
        if _is_sub_agent(self):
            closed.append(self)
        real_close(self)

    monkeypatch.setattr(Agentao, "close", close)
    return closed


def _replace_chat(monkeypatch, body):
    def chat(self, user_message, max_iterations=100, cancellation_token=None, images=None):
        return body(self)

    monkeypatch.setattr(Agentao, "chat", chat)


class _Boom(Exception):
    pass


# Each exit path arranges its case and returns ``(raises, kwargs, result)``: the
# exception ``_run_sync`` must raise (``None`` when it returns), the keyword
# arguments to call it with, and the result it must return.


def _finishes(monkeypatch, tmp_path):
    _replace_chat(monkeypatch, lambda agent: "done")
    return None, {}, "done"


def _raises(monkeypatch, tmp_path):
    def boom(agent):
        raise _Boom

    _replace_chat(monkeypatch, boom)
    return _Boom, {}, None


def _is_cancelled(monkeypatch, tmp_path):
    # The real ``chat()`` runs here, because it does not raise on cancellation:
    # ``runtime/turn.py`` absorbs ``AgentCancelledError`` and returns a marker,
    # so a cancelled sub-agent leaves ``_run_sync`` through its ordinary return.
    # The token is cancelled before the first LLM call, so nothing is sent.
    token = CancellationToken()
    token.cancel("user-cancel")
    return None, {"cancellation_token": token}, "[Cancelled: user-cancel]"


class _SetupFailed(Exception):
    pass


def _fail_setup(monkeypatch):
    """Make the sub-agent's setup, which runs after it is constructed
    (``_drive_sub_agent``), raise where it copies the parent's permission
    policy. Later than its first step on purpose: by then the sub-agent is
    marked as one, which is how the close hooks here tell it from the parent."""
    def snapshot(self, *, project_root):
        raise _SetupFailed("setup failed")

    monkeypatch.setattr(PermissionEngine, "snapshot", snapshot)
    _replace_chat(monkeypatch, lambda agent: pytest.fail("chat() ran past a failed setup"))


def _fails_in_setup(monkeypatch, tmp_path):
    _fail_setup(monkeypatch)
    return _SetupFailed, {}, None


@pytest.mark.parametrize(
    "exit_path", [_finishes, _raises, _is_cancelled, _fails_in_setup],
    ids=["finishes", "raises", "cancelled", "setup-fails"],
)
def test_a_sub_agent_is_closed_on_every_exit_path_and_launches_no_mcp_server(
    tmp_path, marks, monkeypatch, exit_path,
):
    (tmp_path / "user").mkdir()
    parent = Agentao(
        working_directory=tmp_path, api_key="k",
        base_url="https://test.local/v1", model="m",
        project_trust=_trusted(tmp_path),
        enable_builtin_agents=True,
        permission_engine=PermissionEngine(project_root=tmp_path, user_root=tmp_path / "user"),
    )
    closed = _count_sub_agent_closes(monkeypatch)
    try:
        assert len(started(marks)) == 1

        raises, kwargs, expected = exit_path(monkeypatch, tmp_path)
        run = parent.tools.tools["agent_generalist"]._run_sync
        if raises is None:
            result, stats = run("x", **kwargs)
            # Stats read the sub-agent's history, so they have to be taken
            # before it is closed.
            assert result == expected
            assert stats["agent_name"] == "generalist"
        else:
            with pytest.raises(raises):
                run("x", **kwargs)

        assert len(closed) == 1
        _assert_only_the_parents_server_ran(marks, parent)
    finally:
        parent.close()


# ── background: the outcome is published before the close ──────────────────
#
# Each exit path arranges its case and returns ``(during, expected, answer)``:
# a callable run with the task id right after launch, the record fields the
# settled task must carry, and text its result must contain (``None`` when
# there is no result to check).


def _bg_finishes(monkeypatch, store, tmp_path):
    _replace_chat(monkeypatch, lambda agent: "done")
    return (lambda agent_id: None), {"status": "completed"}, "done"


def _bg_raises(monkeypatch, store, tmp_path):
    def boom(agent):
        raise _Boom("boom")

    _replace_chat(monkeypatch, boom)
    return (lambda agent_id: None), {"status": "failed", "error": "boom"}, None


def _bg_is_cancelled(monkeypatch, store, tmp_path):
    # A real cancel of a running task: the sub-agent is inside ``chat()`` when
    # the store signals its token, and the real ``chat()`` then stops before
    # its first LLM call. The stub waits on the token itself rather than on an
    # event of its own, so the test's teardown, which cancels whatever is
    # still in flight, also releases it when an assertion fails first.
    in_chat = threading.Event()
    real_chat = Agentao.chat

    def chat(self, user_message, max_iterations=100, cancellation_token=None, images=None):
        signalled = threading.Event()
        cancellation_token.add_done_callback(signalled.set)
        in_chat.set()
        signalled.wait(10)
        return real_chat(
            self, user_message, max_iterations=max_iterations,
            cancellation_token=cancellation_token, images=images,
        )

    monkeypatch.setattr(Agentao, "chat", chat)

    def cancel(agent_id):
        assert in_chat.wait(10)
        assert store.cancel(agent_id).startswith("Cancellation signal sent")

    # A running cancel settles as ``cancelled`` and keeps the work the run
    # did (#244). ``incomplete_reason`` stays ``None``: it is the "failed, but
    # which kind" discriminator, and the status already names this cause.
    return (
        cancel,
        {"status": "cancelled", "incomplete_reason": None},
        "did not finish: it was cancelled",
    )


def _bg_fails_in_setup(monkeypatch, store, tmp_path):
    # As ``_fails_in_setup``: the background path composes build / drive /
    # close itself, so its setup failure needs its own case.
    _fail_setup(monkeypatch)
    return (lambda agent_id: None), {"status": "failed", "incomplete_reason": None}, None


def _hold_sub_agent_close(monkeypatch):
    """Make every sub-agent's ``close()`` wait until released, then run the
    real one. The parent's close runs straight through."""
    closing, release, closed = threading.Event(), threading.Event(), threading.Event()
    real_close = Agentao.close

    def close(self):
        if _is_sub_agent(self):
            closing.set()
            release.wait(10)
            real_close(self)
            closed.set()
        else:
            real_close(self)

    monkeypatch.setattr(Agentao, "close", close)
    return closing, release, closed


@pytest.mark.parametrize(
    "exit_path", [_bg_finishes, _bg_raises, _bg_is_cancelled, _bg_fails_in_setup],
    ids=["finishes", "raises", "cancelled", "setup-fails"],
)
def test_a_background_sub_agent_publishes_its_outcome_before_it_closes(
    tmp_path, marks, monkeypatch, exit_path,
):
    (tmp_path / "user").mkdir()
    store = BackgroundTaskStore(persistence_dir=None)
    parent = Agentao(
        working_directory=tmp_path, api_key="k",
        base_url="https://test.local/v1", model="m",
        project_trust=_trusted(tmp_path),
        enable_builtin_agents=True, bg_store=store,
        permission_engine=PermissionEngine(project_root=tmp_path, user_root=tmp_path / "user"),
    )
    closing, release, closed = _hold_sub_agent_close(monkeypatch)
    try:
        assert len(started(marks)) == 1

        during, expected, answer = exit_path(monkeypatch, store, tmp_path)
        parent.tools.tools["agent_generalist"].execute(task="x", run_in_background=True)
        (record,) = store.list()
        agent_id = record["id"]
        during(agent_id)

        assert closing.wait(10), "the sub-agent was never closed"

        # While the close is held, the outcome is already out.
        record = store.get(agent_id)
        assert {key: record[key] for key in expected} == expected
        checked = parent.tools.tools["check_background_agent"].execute(agent_id=agent_id)
        if answer is not None:
            assert answer in record["result"]
            assert answer in checked
        notes = store.drain_notifications()
        assert len(notes) == 1 and f"(ID: {agent_id})" in notes[0]
        assert store.get_token(agent_id) is None
        assert "nothing to cancel" in store.cancel(agent_id)
        assert not closed.is_set()

        release.set()
        assert closed.wait(10)
        _assert_only_the_parents_server_ran(marks, parent)
    finally:
        # A failed assertion above can leave the worker blocked in a stub;
        # cancelling what is still in flight lets it finish without an LLM call.
        for task in store.list():
            store.cancel(task["id"])
        release.set()
        parent.close()


# ── a failing close ─────────────────────────────────────────────────────────


def test_a_failing_close_is_logged_and_does_not_replace_the_outcome(
    tmp_path, monkeypatch, caplog,
):
    store = BackgroundTaskStore(persistence_dir=None)
    parent = Agentao(
        working_directory=tmp_path, api_key="k",
        base_url="https://test.local/v1", model="m",
        project_trust=_trusted(tmp_path),
        enable_builtin_agents=True, bg_store=store,
    )
    real_close = Agentao.close

    def close(self):
        if self._drains_background_notifications is False:
            raise RuntimeError("close failed")
        real_close(self)

    monkeypatch.setattr(Agentao, "close", close)
    _replace_chat(monkeypatch, lambda agent: "done")
    wrapper = parent.tools.tools["agent_generalist"]
    try:
        with caplog.at_level(logging.WARNING, logger="agentao.agents.tools"):
            result, _ = wrapper._run_sync("x")
            assert result == "done"

            wrapper.execute(task="x", run_in_background=True)
            assert _eventually(lambda: store.count_in_flight() == 0)
            (record,) = store.list()
            assert record["status"] == "completed"
            # The background close runs after the record settles, so wait for
            # its log line rather than reading the log straight away.
            assert _eventually(lambda: len(_close_failures(caplog)) == 2)
    finally:
        parent.close()


def _close_failures(caplog):
    return [
        r for r in caplog.records
        if r.getMessage() == "Closing a sub-agent failed (generalist)" and r.exc_info
    ]
