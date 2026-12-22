"""The suite never uses the developer's own home (``tests/conftest.py``)."""

import os
from pathlib import Path

import pytest

from agentao.memory import crystallizer, retriever
from agentao.paths import user_root
from agentao.skills import manager as skills_manager
from tests.conftest import _SESSION_HOME


def test_paths_bound_at_import_are_under_the_session_home():
    session_home = Path(_SESSION_HOME.name)
    for path in (
        skills_manager._GLOBAL_SKILLS_DIR,
        crystallizer._GLOBAL_SKILLS_DIR,
        retriever._USERDICT_PATH,
    ):
        assert path.is_relative_to(session_home)


@pytest.mark.parametrize("run", [1, 2])
def test_each_test_starts_with_an_empty_home(run):
    assert os.listdir(Path.home()) == []
    (user_root() / "memory").mkdir(parents=True)
    (user_root() / "memory" / "user.md").write_text("- left behind\n", encoding="utf-8")


def test_a_factory_agent_stays_in_the_test_home(tmp_path):
    from agentao.embedding import build_from_environment

    agent = build_from_environment(working_directory=tmp_path)
    try:
        assert agent.memory_files.root.is_relative_to(Path.home())
        assert (user_root() / "memory.db").exists()
    finally:
        agent.close()
