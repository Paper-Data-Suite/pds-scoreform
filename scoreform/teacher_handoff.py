"""Bounded Core teacher-menu adapter for safe ScoreForm menu boundaries."""
from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import TextIO
from uuid import uuid4

from pds_core.class_metadata import load_class_metadata_for_class
from pds_core.classes import load_class_roster
from pds_core.routes import class_metadata_path, class_roster_path
from pds_core.school_years import get_active_school_year
from pds_core.standards import standards_library_path

from scoreform import workspace
from scoreform.assignment import load_assignment
from scoreform.assignment_context import AssignmentContextSession
from scoreform.work_paths import scoreform_work_paths

# Core 0.6.8 advertises the classroom capability but is affected by #263.
# Do not activate a shared WRITE surface based only on a capability or a
# greater version. Core 0.6.9 is the exact reviewed #263 corrected release.
# This enables the shared Core candidate path, not operational deployment.
APPROVED_CLASSROOM_CORE_RELEASES: frozenset[str] = frozenset({"0.6.9"})
_CLASSROOM = frozenset({"classroom.menu.v1", "classroom.roster_edits.v1"})
_NOTES = frozenset({"terminal.notes_command.v1", "notes.records.v1", "notes.menu.v1"})


@dataclass(frozen=True)
class TeacherVisit:
    message: str
    quit_requested: bool = False
    main_menu_requested: bool = False


def interactive_teacher_session() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _digest(path: Path) -> bytes | None:
    try:
        return hashlib.sha256(path.read_bytes()).digest()
    except FileNotFoundError:
        return None


def _witness(session: AssignmentContextSession):
    """Reread canonical identities and revisions, never pass them to Core."""
    root = workspace.resolve_workspace_root().resolve()
    session.bind_workspace(root)
    year = get_active_school_year(root)
    references = tuple(dict.fromkeys(
        ([session.active] if session.active is not None else []) + list(session.recent)
    ))
    records = []
    for ref in references:
        roster = load_class_roster(root, ref.class_id)
        metadata_path = class_metadata_path(root, ref.class_id)
        if metadata_path.exists():
            class_metadata = load_class_metadata_for_class(root, ref.class_id)
            if year is not None and class_metadata.school_year != year:
                raise ValueError("Selected class is outside the active school year.")
        elif year is not None:
            raise ValueError("Selected class metadata is missing.")
        assignment_path = scoreform_work_paths(root, ref.class_id, ref.assignment_id).assignment_path
        assignment = load_assignment(assignment_path)
        if assignment is None or assignment["assignment_id"] != ref.assignment_id:
            raise ValueError("Selected assignment is unavailable.")
        records.append((ref, roster, _digest(class_roster_path(root, ref.class_id)),
                        _digest(metadata_path), _digest(assignment_path)))
    return root, year, tuple(records), _digest(standards_library_path(root))


def _clear(session: AssignmentContextSession) -> None:
    session.clear_active()
    session.clear_recent()


def _refresh(session: AssignmentContextSession, before, *, force_clear: bool) -> str:
    try:
        after = _witness(session)
        if not force_clear and before is not None and after == before:
            return "Assignment context refreshed."
    except Exception:
        pass
    _clear(session)
    return "Assignment context cleared; select the class and assignment again."


def visit_teacher_menu(
    session: AssignmentContextSession,
    *,
    notes: bool,
    interactive: bool,
    read_line: Callable[[], str],
    output: TextIO,
    error_output: TextIO | None = None,
    choice: str = ":notes",
) -> TeacherVisit:
    """Only call Core from a menu choice, never from a data-entry prompt."""
    feature = "Notes & Tasks" if notes else "Workspace & Classroom Management"
    if not interactive:
        return TeacherVisit(f"{feature} requires an interactive session.")
    try:
        from pds_core import teacher_experience, teacher_menus
        from pds_core.teacher_context import (
            SharedTeacherMenuRequest,
            SharedTeacherMenuResult,
            TeacherChangeScope,
            TeacherContextHint,
            TeacherDurability,
            TeacherMenuExit,
        )

        capabilities = teacher_experience.get_teacher_experience_capabilities()
        if (
            type(capabilities) is not frozenset
            or teacher_experience.TEACHER_EXPERIENCE_CONTRACT_VERSION != "1"
            or not (_NOTES if notes else _CLASSROOM).issubset(capabilities)
        ):
            return TeacherVisit(f"{feature} is unavailable with this Core build.")
        if not notes and version("pds-core") not in APPROVED_CLASSROOM_CORE_RELEASES:
            return TeacherVisit(
                "Shared classroom writes are held: use a reviewed corrected Core release. "
                "No ScoreForm roster-write fallback is available."
            )
        if notes:
            from pds_core.teacher_commands import (
                PromptKind,
                SharedTeacherCommand,
                parse_shared_teacher_command,
            )
            if parse_shared_teacher_command(
                choice, prompt_kind=PromptKind.MENU_CHOICE,
                interactive=True, allow_notes=True,
            ) is not SharedTeacherCommand.NOTES:
                return TeacherVisit("Notes command not recognized.")
        root = workspace.resolve_workspace_root().resolve()
    except (ImportError, AttributeError, TypeError, ValueError, OSError, RuntimeError):
        return TeacherVisit(f"{feature} unavailable; verify the installed Core and workspace.")
    try:
        before = _witness(session)
    except Exception:
        before = None
        _clear(session)
        if notes:
            return TeacherVisit("Assignment context could not be verified. Select it again.")
    # Notes is scoped to the selected workspace, with no student or work values.
    # Classroom deliberately omits the root hint so saved preference changes can
    # be revalidated by Core against the effective selection.
    request = SharedTeacherMenuRequest(
        caller_application="ScoreForm", return_token=uuid4().hex,
        context=TeacherContextHint(workspace_root=root if notes else None),
    )
    allowed_scopes = ({TeacherChangeScope.NOTES} if notes else {
        TeacherChangeScope.WORKSPACE, TeacherChangeScope.SCHOOL_YEAR,
        TeacherChangeScope.CLASS, TeacherChangeScope.ROSTER, TeacherChangeScope.STANDARDS,
    })
    try:
        controller = (teacher_menus.run_notes_tasks_menu if notes
                      else teacher_menus.run_workspace_classroom_menu)
        result = controller(request, read_line=read_line, output=output,
                            error_output=error_output, interactive=True)
        if (not isinstance(result, SharedTeacherMenuResult)
                or result.return_token != request.return_token
                or not result.change_scopes.issubset(allowed_scopes)):
            raise ValueError("invalid receipt")
    except (Exception, KeyboardInterrupt):
        return TeacherVisit(
            f"{feature} return could not be verified; inspect Core before retrying. "
            + _refresh(session, before, force_clear=True)
        )
    durability = {
        TeacherDurability.NO_CHANGE: "No changes reported.",
        TeacherDurability.COMMITTED: "Changes saved.",
        TeacherDurability.PARTIAL: "Some changes saved; inspect Core.",
        TeacherDurability.INDETERMINATE: "Save status uncertain; inspect Core.",
    }[result.durability]
    refresh = _refresh(
        session, before,
        force_clear=(result.durability in (TeacherDurability.PARTIAL, TeacherDurability.INDETERMINATE)
                     or (not notes and result.durability is not TeacherDurability.NO_CHANGE)),
    )
    return TeacherVisit(f"{result.message} {durability} {refresh}",
                        result.exit is TeacherMenuExit.QUIT,
                        result.exit is TeacherMenuExit.MAIN_MENU)
