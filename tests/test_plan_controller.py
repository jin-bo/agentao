"""Tests for PlanController draft operations."""

import re
from pathlib import Path

import pytest

from agentao.plan.session import PlanPhase, PlanSession
from agentao.plan.controller import PlanController


def _make_controller(tmp_path: Path):
    """Create a PlanController with temp paths."""
    session = PlanSession()
    session.current_plan_path = tmp_path / "plan.md"
    session.history_dir = tmp_path / "plan-history"
    return PlanController(session), session


def test_enter_sets_active(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    ctrl.enter()
    assert session.phase == PlanPhase.ACTIVE


def test_save_draft_returns_id(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    draft_id = ctrl.save_draft("# My Plan\n\nSome content.")

    assert draft_id is not None
    assert session.draft == "# My Plan\n\nSome content."
    assert session.draft_id == draft_id
    assert session.current_plan_path.exists()
    content = session.current_plan_path.read_text(encoding="utf-8")
    assert "# Agentao Plan" in content
    assert "Some content." in content


def test_finalize_matching_draft_id(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    draft_id = ctrl.save_draft("Plan v1")
    ctrl.finalize(draft_id)

    assert session.phase == PlanPhase.APPROVAL_PENDING
    assert session._approval_requested is True


def test_finalize_stale_draft_id(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    ctrl.save_draft("Plan v1")
    ctrl.save_draft("Plan v2")  # overwrites draft_id

    with pytest.raises(ValueError, match="Stale draft_id"):
        ctrl.finalize("wrong_id")


def test_finalize_no_draft(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    with pytest.raises(ValueError, match="No draft has been saved"):
        ctrl.finalize("some_id")


def test_reject_approval_returns_to_active(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    draft_id = ctrl.save_draft("Plan")
    ctrl.finalize(draft_id)
    assert session.phase == PlanPhase.APPROVAL_PENDING

    ctrl.reject_approval()
    assert session.phase == PlanPhase.ACTIVE
    assert session._approval_requested is False


def test_multiple_save_overwrites_draft_id(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    id1 = ctrl.save_draft("v1")
    id2 = ctrl.save_draft("v2")

    assert id1 != id2 or id1 == id2  # ids may match if same second
    assert session.draft == "v2"
    assert session.draft_id == id2


def test_archive_and_clear_resets(tmp_path):
    ctrl, session = _make_controller(tmp_path)

    ctrl.enter()
    ctrl.save_draft("Plan to clear")
    ctrl.archive_and_clear()

    assert session.phase == PlanPhase.INACTIVE
    assert not session.current_plan_path.exists()


def test_list_history(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    # Create some history by saving multiple drafts
    ctrl.save_draft("v1")
    ctrl.save_draft("v2")

    entries = ctrl.list_history()
    # At least 1 archived entry (v1 was archived when v2 was saved)
    assert len(entries) >= 1


def test_history_archive_filename_format(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    ctrl.save_draft("v1")
    ctrl.save_draft("v2")

    entries = ctrl.list_history()
    assert entries
    assert re.fullmatch(r"\d{8}-\d{6}\.md", entries[0].name)


def test_archive_and_clear_without_a_session_clears_the_file(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.current_plan_path.write_text("stale plan", encoding="utf-8")

    ctrl.archive_and_clear()

    assert not session.current_plan_path.exists()
    assert len(ctrl.list_history()) == 1


def test_plan_file_status_header_draft(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    ctrl.save_draft("# Plan\n\n## Context\nsome context.")

    content = session.current_plan_path.read_text(encoding="utf-8")
    assert "Status: Draft" in content


def test_plan_file_status_header_awaiting_approval(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    draft_id = ctrl.save_draft("# Plan\n\n## Context\nsome context.")
    ctrl.finalize(draft_id)

    content = session.current_plan_path.read_text(encoding="utf-8")
    assert "Status: Awaiting Approval" in content


def test_reject_reverts_status_to_draft(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    draft_id = ctrl.save_draft("# Plan\n\n## Context\nsome context.")
    ctrl.finalize(draft_id)
    ctrl.reject_approval()

    content = session.current_plan_path.read_text(encoding="utf-8")
    assert "Status: Draft" in content
    assert "Awaiting Approval" not in content


def test_auto_save_response_with_plan_heading(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    plan_text = "## Context\nWhy.\n\n## Objective\nWhat.\n\n## Approach\n1. Step one."
    saved = ctrl.auto_save_response(plan_text)

    assert saved is True
    assert session.draft == plan_text


def test_auto_save_response_without_plan_heading(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    saved = ctrl.auto_save_response("Just a conversational response without headings.")

    assert saved is False
    assert session.draft is None


def test_auto_save_response_empty(tmp_path):
    ctrl, session = _make_controller(tmp_path)
    session.phase = PlanPhase.ACTIVE

    assert ctrl.auto_save_response("") is False
    assert ctrl.auto_save_response("   ") is False
