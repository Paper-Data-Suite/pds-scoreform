"""Safe, capability-scoped Core menu handoff and caller context."""
from __future__ import annotations

import io
from importlib import metadata

import pytest
from pds_core.classes import write_class_roster
from pds_core.rosters import create_roster

from scoreform import folders, teacher_handoff
from scoreform.assignment_context import AssignmentContextRef, AssignmentContextSession
from scoreform.work_paths import scoreform_work_paths


def _visit(session, *, notes=False, interactive=True, read_line=lambda: "B\n"):
    return teacher_handoff.visit_teacher_menu(
        session, notes=notes, interactive=interactive,
        read_line=read_line, output=io.StringIO(), error_output=io.StringIO(),
    )


def _seed(root):
    rows = [{"student_id": "0001", "first_name": "Synthetic", "last_name": "Learner", "period": "1"}]
    write_class_roster(root, create_roster("class1", rows))
    assert folders.setup_assignment_folder(
        {"class_id": "class1", "students": rows},
        {"assignment_id": "quiz", "title": "Synthetic", "question_count": 1,
         "choices": ["A", "B", "C", "D"], "answer_key": {"1": "A"}, "standards": {"1": []}},
        workspace_root=root,
    )
    session = AssignmentContextSession()
    session.activate(AssignmentContextRef("class1", "quiz"), workspace_root=root)
    return session


def test_noninteractive_never_opens_shared_menu(tmp_path):
    assert "interactive" in _visit(AssignmentContextSession(), interactive=False).message
    assert not list(tmp_path.iterdir())


def test_exact_core_classroom_release_gate(tmp_path):
    if metadata.version("pds-core") == "0.6.9":
        session = _seed(tmp_path)
        result = _visit(session)
        assert "context refreshed" in result.message
        assert session.active is not None
    else:
        result = _visit(AssignmentContextSession())
        assert "unavailable" in result.message or "held" in result.message
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("change", ["none", "assignment", "bad_receipt", "quit", "main"])
def test_approved_core_classroom_revalidates_context(tmp_path, monkeypatch, change):
    teacher_menus = pytest.importorskip("pds_core.teacher_menus")
    from pds_core.teacher_context import (
        SharedTeacherMenuResult,
        TeacherDurability,
        TeacherMenuExit,
    )
    session = _seed(tmp_path)
    # In-memory qualification only: no shipping activation or runtime flag.
    monkeypatch.setattr(teacher_handoff, "APPROVED_CLASSROOM_CORE_RELEASES",
                        frozenset({metadata.version("pds-core")}))
    calls = []
    def invoke(request, **kwargs):
        calls.append(request)
        assert request.context.workspace_root is None
        assert request.context.class_id is None and request.context.work is None
        if change == "assignment":
            path = scoreform_work_paths(tmp_path, "class1", "quiz").assignment_path
            path.write_bytes(path.read_bytes() + b" ")
        return SharedTeacherMenuResult(
            "wrong_token" if change == "bad_receipt" else request.return_token,
            {"quit": TeacherMenuExit.QUIT, "main": TeacherMenuExit.MAIN_MENU}.get(change, TeacherMenuExit.BACK),
            TeacherDurability.NO_CHANGE, frozenset(), "Returned.",
        )
    monkeypatch.setattr(teacher_menus, "run_workspace_classroom_menu", invoke)
    result = _visit(session)
    assert len(calls) == 1
    assert (session.active is None) == (change in {"assignment", "bad_receipt"})
    assert result.quit_requested == (change == "quit")
    assert result.main_menu_requested == (change == "main")


def test_real_notes_back_keeps_context(tmp_path):
    pytest.importorskip("pds_core.teacher_menus")
    session = _seed(tmp_path)
    result = _visit(session, notes=True)
    assert "context refreshed" in result.message
    assert session.active is not None


def test_real_classroom_back_with_test_only_qualification(tmp_path, monkeypatch):
    pytest.importorskip("pds_core.teacher_menus")
    session = _seed(tmp_path)
    monkeypatch.setattr(teacher_handoff, "APPROVED_CLASSROOM_CORE_RELEASES",
                        frozenset({metadata.version("pds-core")}))
    # Only navigate Back; no classroom writer is invoked on released 0.6.8.
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = _visit(session)
    assert "context refreshed" in result.message
    assert session.active is not None
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_shared_classroom_receipt_does_not_preserve_changed_workspace(tmp_path, monkeypatch):
    teacher_menus = pytest.importorskip("pds_core.teacher_menus")
    from pds_core.teacher_context import (
        SharedTeacherMenuResult,
        TeacherDurability,
        TeacherMenuExit,
    )
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    session = _seed(first)
    _seed(second)
    monkeypatch.setenv("PDS_WORKSPACE_ROOT", str(first))
    monkeypatch.setattr(teacher_handoff, "APPROVED_CLASSROOM_CORE_RELEASES",
                        frozenset({metadata.version("pds-core")}))
    def invoke(request, **kwargs):
        monkeypatch.setenv("PDS_WORKSPACE_ROOT", str(second))
        return SharedTeacherMenuResult(request.return_token, TeacherMenuExit.BACK,
                                       TeacherDurability.NO_CHANGE, frozenset(), "Returned.")
    monkeypatch.setattr(teacher_menus, "run_workspace_classroom_menu", invoke)
    result = _visit(session)
    assert "context cleared" in result.message
    assert session.active is None and not session.recent


@pytest.mark.parametrize("reported_version", ["0.6.8", "0.6.10"])
def test_unreviewed_classroom_release_refused_before_menu(monkeypatch, tmp_path, reported_version):
    monkeypatch.setattr(teacher_handoff, "version", lambda name: reported_version)
    result = _visit(AssignmentContextSession(), read_line=lambda: pytest.fail("opened menu"))
    assert "writes are held" in result.message
    assert not list(tmp_path.iterdir())
