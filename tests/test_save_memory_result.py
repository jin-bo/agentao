"""The ``save_memory`` result names where the entry went (#751).

The reporter asked the agent to save a project preference and say where it
went. The tool answered ``Saved memory: <key>`` and nothing else, so the reply
described a location the run never saw. The result now states the scope the
entry was saved in, the store that holds it, whether that scope was inferred,
and when a ``user`` scope was downgraded to ``project``
(``docs/design/file-based-memory.md`` §5, the 0.5.x fix).
"""

from __future__ import annotations

from typing import Optional

from agentao.memory import MemoryManager
from agentao.memory.models import MemoryRecord
from agentao.memory.storage import SQLiteMemoryStore
from agentao.tools import SaveMemoryTool


def _manager(tmp_path, *, user: bool = True) -> MemoryManager:
    return MemoryManager(
        project_store=SQLiteMemoryStore.open(tmp_path / "project" / "memory.db"),
        user_store=SQLiteMemoryStore.open(tmp_path / "user" / "memory.db") if user else None,
    )


class TestScopeAndStore:
    def test_explicit_project_scope_names_the_project_file(self, tmp_path):
        result = _manager(tmp_path).save_from_tool(
            "test_runner", "use pytest", [], scope="project",
        )
        assert result.startswith("Saved memory: test_runner")
        assert "scope: project;" in result
        assert str(tmp_path / "project" / "memory.db") in result
        assert "inferred" not in result

    def test_explicit_user_scope_names_the_user_file(self, tmp_path):
        result = _manager(tmp_path).save_from_tool(
            "editor", "uses vim", [], scope="user",
        )
        assert "scope: user;" in result
        assert str(tmp_path / "user" / "memory.db") in result

    def test_inferred_scope_is_said_to_be_inferred(self, tmp_path):
        # The #751 shape: a project preference tagged the natural way. The
        # classifier sends a ``preference`` tag to the user store; the model
        # now sees that instead of assuming project.
        result = _manager(tmp_path).save_from_tool(
            "project_build_tool", "use uv", ["preference"],
        )
        assert "scope: user, inferred from the key and tags;" in result
        assert str(tmp_path / "user" / "memory.db") in result

    def test_the_value_is_not_echoed(self, tmp_path):
        result = _manager(tmp_path).save_from_tool(
            "k", "a distinctive value 8231", [], scope="project",
        )
        assert "8231" not in result


class TestDowngrade:
    def test_explicit_user_scope_without_a_user_store_says_so(self, tmp_path):
        result = _manager(tmp_path, user=False).save_from_tool(
            "editor", "uses vim", [], scope="user",
        )
        assert "scope: project;" in result
        assert "User scope was requested" in result
        assert "no user memory store" in result
        assert str(tmp_path / "project" / "memory.db") in result

    def test_inferred_user_scope_without_a_user_store_says_so(self, tmp_path):
        result = _manager(tmp_path, user=False).save_from_tool(
            "user_language", "zh", [],
        )
        assert "scope: project;" in result
        assert "User scope was inferred from the key and tags" in result
        # The scope it landed in was not inferred: the downgrade decided it.
        assert "project, inferred" not in result

    def test_no_downgrade_note_when_none_happened(self, tmp_path):
        result = _manager(tmp_path).save_from_tool(
            "user_language", "zh", [],
        )
        assert "no user memory store" not in result


class TestStoreLocation:
    def test_in_memory_store_is_reported_as_not_persisted(self):
        manager = MemoryManager(project_store=SQLiteMemoryStore(":memory:"))
        result = manager.save_from_tool("k", "v", [], scope="project")
        assert "not persisted" in result
        assert ":memory:" not in result

    def test_a_store_without_a_path_is_named_by_its_class(self):
        class DictStore:
            """A host store that keeps records in a dict and exposes no path."""

            def __init__(self) -> None:
                self.rows: dict = {}

            def get_memory_by_scope_key(self, scope: str, key: str) -> Optional[MemoryRecord]:
                return self.rows.get((scope, key))

            def upsert_memory(self, record: MemoryRecord) -> MemoryRecord:
                self.rows[(record.scope, record.key_normalized)] = record
                return record

        manager = MemoryManager(project_store=DictStore())  # type: ignore[arg-type]
        result = manager.save_from_tool("k", "v", [], scope="project")
        assert "store: DictStore" in result

    def test_a_non_string_db_path_is_not_trusted(self):
        class OddStore(SQLiteMemoryStore):
            pass

        store = OddStore(":memory:")
        store.db_path = 42  # type: ignore[assignment]
        assert MemoryManager._store_location(store) == "OddStore"


class TestFailures:
    def test_refused_and_failed_saves_are_unchanged(self, tmp_path):
        manager = _manager(tmp_path)
        refused = manager.save_from_tool("k", "sk-ant-api03-" + "a" * 90, [], scope="project")
        assert refused.startswith("Refused to save")
        failed = manager.save_from_tool("k", "", [], scope="project")
        assert failed.startswith("Error saving memory")

    def test_upsert_still_returns_the_record(self, tmp_path):
        from agentao.memory.models import SaveMemoryRequest

        saved = _manager(tmp_path, user=False).upsert(
            SaveMemoryRequest(key="k", value="v", tags=[], scope="user"),
        )
        assert isinstance(saved, MemoryRecord)
        assert saved.scope == "project"


class TestToolSchema:
    def test_scope_stays_optional(self, tmp_path):
        tool = SaveMemoryTool(memory_manager=_manager(tmp_path))
        assert tool.parameters["required"] == ["key", "value"]
        assert tool.parameters["properties"]["scope"]["enum"] == ["user", "project"]

    def test_description_asks_for_explicit_scope_and_the_result(self, tmp_path):
        tool = SaveMemoryTool(memory_manager=_manager(tmp_path))
        assert "Pass scope explicitly" in tool.description
        assert "use only that result" in tool.description

    def test_tool_result_carries_the_location(self, tmp_path):
        tool = SaveMemoryTool(memory_manager=_manager(tmp_path))
        result = tool.execute(key="test_runner", value="use pytest", scope="project")
        assert str(tmp_path / "project" / "memory.db") in result


class TestHostOverrides:
    def test_a_host_upsert_override_sees_every_tool_save(self, tmp_path):
        seen = []

        class AuditedManager(MemoryManager):
            def upsert(self, request):
                seen.append(request.key)
                return super().upsert(request)

        manager = AuditedManager(
            project_store=SQLiteMemoryStore.open(tmp_path / "memory.db"),
        )
        manager.save_from_tool("test_runner", "use pytest", [], scope="project")
        assert seen == ["test_runner"]

    def test_a_host_redirect_is_not_called_a_downgrade(self, tmp_path):
        class ProjectOnly(MemoryManager):
            def upsert(self, request):
                request.scope = "project"
                return super().upsert(request)

        manager = ProjectOnly(
            project_store=SQLiteMemoryStore.open(tmp_path / "p.db"),
            user_store=SQLiteMemoryStore.open(tmp_path / "u.db"),
        )
        result = manager.save_from_tool("editor", "uses vim", [], scope="user")
        assert "scope: project;" in result
        assert "no user memory store" not in result

    def test_tags_none_does_not_turn_a_save_into_an_error(self, tmp_path):
        result = _manager(tmp_path).save_from_tool(
            "k", "v", None, scope="project",  # type: ignore[arg-type]
        )
        assert result.startswith("Saved memory: k")
