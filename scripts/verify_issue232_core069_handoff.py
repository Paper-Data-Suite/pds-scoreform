"""Installed ScoreForm #231/#232 rehearsal with released Core 0.6.9.

Run only in a fresh, marked, isolated synthetic lab. The actual Core controllers
and ScoreForm Home/Assignment Management entry points run under scripted
terminal I/O. No runtime feature flag or replacement controller enables writes.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import runpy
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

CLASS = "fictional_class"
WORK = "fictional_work"
YEAR = "2030-2031"
STAMP = datetime(2030, 9, 1, tzinfo=timezone.utc)
ROWS = [
    {"student_id": "0001", "first_name": "Fiction", "last_name": "One", "period": "1"},
    {"student_id": "0002", "first_name": "Fiction", "last_name": "Two", "period": "1"},
]
PROFILE_KEYS = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def snapshot(root: Path):
    return {p.relative_to(root).as_posix(): (sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in root.rglob("*")}


def require_unchanged(before, after, scope, name):
    """Check a nonempty file baseline and detect additions, removals and edits."""
    def select(files):
        return {k: v for k, v in files.items()
                if (scope in k if scope.startswith("/") else k.startswith(scope))}

    baseline = select(before)
    require(any(v is not None for v in baseline.values()), f"{name}: no files matched {scope}.")
    require(baseline == select(after), f"{name}: content changed under {scope}.")


def exercise(root: Path) -> dict:
    from pds_core import enrollment_history as history
    from pds_core.class_metadata import (
        create_class_metadata,
        write_class_metadata_for_class,
    )
    from pds_core.classes import load_class_roster, write_class_roster
    from pds_core.notes_service import list_notes
    from pds_core.rosters import create_roster
    from pds_core.school_years import close_school_year, open_school_year
    from pds_core.workspace import (
        ensure_workspace_root,
        get_workspace_config_path,
        resolve_workspace_root,
        save_workspace_root,
    )

    from scoreform import cli, folders, teacher_handoff
    from scoreform.assignment_context import (
        AssignmentContextRef,
        AssignmentContextSession,
    )
    from scoreform.roster_workflows import NATIVE_ROSTER_REFUSAL
    from scoreform.work_paths import scoreform_work_paths

    require(version("pds-core") == "0.6.9", "Exact released Core 0.6.9 required.")
    require(teacher_handoff.APPROVED_CLASSROOM_CORE_RELEASES == frozenset({"0.6.9"}),
            "Candidate release gate not exact.")
    root.mkdir()
    original_env = {k: os.environ[k] for k in ("PDS_WORKSPACE_ROOT", *PROFILE_KEYS)}
    cases = []

    def seed(path: Path, rows):
        path.mkdir()
        ensure_workspace_root(path)
        open_school_year(path, YEAR, opened_at=STAMP)
        write_class_metadata_for_class(path, create_class_metadata(CLASS, YEAR, created_at=STAMP))
        write_class_roster(path, create_roster(CLASS, rows))
        require(folders.setup_assignment_folder(
            {"class_id": CLASS, "students": rows},
            {"assignment_id": WORK, "title": "Fictional", "question_count": 1,
             "choices": ["A", "B", "C", "D"], "answer_key": {"1": "A"}, "standards": {"1": []}},
            workspace_root=path,
        ) is not None, "Fixture assignment setup refused.")

    def case(name, home_choices, core_choices, change=None, expected="unchanged"):
        area = root / name
        area.mkdir()
        profile = area / "profile"
        profile.mkdir()
        for key in PROFILE_KEYS:
            os.environ[key] = str(profile)
        first, second = area / "a", area / "b"
        tracked = expected in {"edit", "remove"}
        fixture = [dict(row) for row in ROWS]
        if tracked:
            fixture[1]["last_name"] = fixture[0]["last_name"]
        seed(first, fixture)
        seed(second, ROWS)
        os.environ["PDS_WORKSPACE_ROOT"] = str(first)
        require(get_workspace_config_path().is_relative_to(profile), "Profile escaped lab.")
        if change == "saved":
            # Deliberate synthetic selection-switch case. Both roots and the
            # saved configuration are inside this per-case lab profile.
            save_workspace_root(first)
            del os.environ["PDS_WORKSPACE_ROOT"]
        require(resolve_workspace_root().resolve() == first, "Fixture selection mismatch.")
        session = AssignmentContextSession()
        ref = AssignmentContextRef(CLASS, WORK)
        session.activate(ref, workspace_root=first)
        if tracked:
            history.commit_enrollment_baseline(
                history.plan_enrollment_baseline(first, CLASS, YEAR),
                confirmed=True, verified_local_admin=True,
            )
            original = load_class_roster(first, CLASS).students[0]
        initial_a, initial_b = snapshot(first), snapshot(second)
        witness = None

        class ScriptedTerminal(io.StringIO):
            def readline(self, size=-1):
                nonlocal witness
                answer = super().readline(size)
                if answer.strip() == "C" and witness is None:
                    if change == "environment":
                        os.environ["PDS_WORKSPACE_ROOT"] = str(second)
                    elif change == "saved":
                        save_workspace_root(second)
                    elif change == "year":
                        close_school_year(first, closed_at=datetime(2031, 6, 1, tzinfo=timezone.utc))
                    witness = snapshot(first)
                return answer

        out, err = io.StringIO(), io.StringIO()
        # Simulate an interactive terminal, with actual public menu entry and
        # real Core controllers, not a substituted receipt or writer.
        with (patch("builtins.input", side_effect=home_choices),
              patch.object(sys, "stdin", ScriptedTerminal("\n".join(core_choices) + "\n")),
              patch.object(teacher_handoff, "interactive_teacher_session", return_value=True),
              patch.object(cli, "clear_screen"),
              redirect_stdout(out), redirect_stderr(err)):
            require(cli.launch_menu(context_session=session) == 0, f"{name}: menu failed.")
        transcript = out.getvalue() + "\n" + err.getvalue()
        (area / "transcript.txt").write_text(transcript, encoding="utf-8")
        require(snapshot(second) == initial_b, f"{name}: second workspace changed.")
        after = snapshot(first)
        context_retained = session.active == ref and session.recent == (ref,)
        if tracked:
            require(witness is not None and after != witness, f"{name}: missing commit.")
            require("ID: 0001" in transcript and "ID: 0002" in transcript, f"{name}: IDs missing.")
            require(session.active is None and not session.recent, f"{name}: stale context.")
            require("Changes saved." in transcript, f"{name}: no save receipt.")
            rows = load_class_roster(first, CLASS).students
            require(rows and rows[0] == original, f"{name}: namesake changed.")
            require_unchanged(initial_a, after, "/modules/scoreform/", name)
            membership = history.query_enrollment_membership(first, CLASS, YEAR, "0002")
            require(membership.history_integrity == "coherent", f"{name}: damaged history.")
            if expected == "edit":
                require(len(rows) == 2 and rows[1].student_id == "0002"
                        and rows[1].period == "4" and membership.status == "current",
                        f"{name}: wrong edit or enrollment.")
            else:
                require(len(rows) == 1 and membership.status == "historically_verified",
                        f"{name}: removal lost enrollment history.")
        elif expected == "committed":
            require(witness is not None and after != witness, f"{name}: no actual commit.")
            ids = [r.student_id for r in load_class_roster(first, CLASS).students]
            require(ids == ["0001", "0002", "0003"], f"{name}: wrong roster.")
            require(not context_retained and not session.recent, f"{name}: stale context retained.")
            require("Changes saved." in transcript, f"{name}: no save receipt.")
        elif expected == "refused":
            require(witness is not None and after == witness, f"{name}: mutation after drift.")
            require(not context_retained and not session.recent, f"{name}: stale context retained.")
            require("No changes reported." in transcript, f"{name}: no refusal receipt.")
        elif expected == "notes":
            notes = list_notes(first, include_archived=True)
            require(len(notes) == 1 and notes[0].category == "task"
                    and notes[0].text == "Synthetic task" and notes[0].context is None,
                    f"{name}: task not saved exactly or unexpectedly scoped.")
            require(context_retained, f"{name}: unchanged assignment context lost.")
            work = scoreform_work_paths(first, CLASS, WORK)
            require_unchanged(initial_a, after, "classes/", name)
            require(work.assignment_path.is_file(), f"{name}: assignment disappeared.")
        else:
            require(after == initial_a, f"{name}: unexpected workspace writes.")
            require(context_retained, f"{name}: unchanged context lost.")
            if name == "native_roster_refusal":
                require(NATIVE_ROSTER_REFUSAL in transcript, f"{name}: no native refusal.")
            else:
                require("Assignment context refreshed." in transcript, f"{name}: no refresh receipt.")
        cases.append({"case": name, "expected": expected, "status": "PASS",
                      "context_retained": context_retained, "other_workspace_unchanged": True})

    add = ["2", "1", "A", "0003", "Fiction", "Three", "1", "DONE"]
    try:
        case("tracked_edit", ["3", "5"], ["2", "1", "2", "E", "period", "4", "DONE", "C", "M"],
             expected="edit")
        case("tracked_remove", ["3", "5"], ["2", "1", "2", "R", "C", "M"], expected="remove")
        case("classroom_back", ["3", "5"], ["B"])
        case("classroom_add", ["3", "5"], [*add, "C", "M"], expected="committed")
        case("classroom_cancel", ["3", "5"], [*add, "B", "M"])
        for drift in ("environment", "saved", "year"):
            case("classroom_drift_" + drift, ["3", "5"], [*add, "C", "M"],
                 change=drift, expected="refused")
        case("notes_home_back", ["6", "5"], ["B"])
        case("notes_home_save", ["6", "5"], ["1", "2", "Synthetic task", ":save", "B"],
             expected="notes")
        case("notes_assignment_back", ["1", ":notes", "B", "5"], ["B"])
        case("native_roster_refusal", ["2", "3", "", "B", "5"], [])
    finally:
        os.environ.update(original_env)
    return {"core": version("pds-core"), "scoreform": version("scoreform"),
            "terminal": "scripted interactive I/O", "cases": cases, "status": "PASS"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=231)
    parser.add_argument("--menu-only", action="store_true")
    args = parser.parse_args()
    recipe = runpy.run_path(str(Path(__file__).with_name("verify_issue231_synthetic_workload.py")))
    recipe["guard"](args.lab, args.workspace)
    # Guard first, then installed provenance checks. No source-shadow import.
    import pds_core

    import scoreform
    for module in (pds_core, scoreform):
        require(Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()),
                "Package imported outside isolated installed environment.")
    require(version("pds-core") == "0.6.9", "Wrong Core version.")
    if args.menu_only:
        args.workspace.mkdir()
        lifecycle = None
    else:
        lifecycle = recipe["run"](args.workspace, args.seed)
    menu = exercise(args.workspace / "issue232-menu")
    receipt = {"lifecycle": lifecycle, "menu": menu, "physical": "NOT RUN",
               "suite_managed": "NOT RUN", "status": "PASS"}
    (args.workspace / "issue231-232-combined-receipt.json").write_text(
        json.dumps(receipt, sort_keys=True, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
