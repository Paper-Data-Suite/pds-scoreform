"""Owner-module synthetic fixture recipe (no production data, no Lab admission).

Creates a fresh marked, guarded 29-student native workload with reproducible
fictional inputs. Runs actual ScoreForm generation, digital return, scoring,
manual successor, manifest and publication. Not physical scanner qualification.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import stat
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

MARKER = {
    "schema": "pds_scoreform_issue231_lab_v1",
    "fixture_family": "pds-synthetic-lab-v1",
    "synthetic_only": True,
}
CLASS_ID = "fictional_29"
WORK_ID = "seeded_quiz"
YEAR = "2026-2027"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _unredirected(path: Path, *, absent=False) -> None:
    require(path.is_absolute() and path.resolve(strict=False) == path, "Noncanonical path.")
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            require(absent and item == path, "Required path missing.")
            continue
        require(not stat.S_ISLNK(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ), "Reparse or symbolic link refused.")
        require(stat.S_ISDIR(info.st_mode), "Required directory is not a directory.")


def guard(lab: Path, root: Path) -> None:
    """Validate before importing any PDS module or making workspace changes."""
    _unredirected(lab)
    _unredirected(lab / "workspaces")
    marker = lab / ".pds-scoreform-synthetic-lab.json"
    info = marker.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not (
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    ), "Invalid lab marker identity.")
    require(info.st_size <= 1024 and json.loads(marker.read_text(encoding="utf-8")) == MARKER,
            "Unrecognized synthetic laboratory.")
    require(root.parent == lab / "workspaces" and root.name.startswith("scoreform-"),
            "Use a new direct lab workspace.")
    _unredirected(root, absent=True)
    require(not root.exists() and not root.is_symlink(), "Workspace must be absent.")
    require(os.environ.get("PDS_WORKSPACE_ROOT") == str(root), "Explicit workspace mismatch.")
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
                "TEMP", "TMP", "TMPDIR"):
        value = Path(os.environ.get(key, ""))
        require(value.is_relative_to(lab) and value != lab, "Profile/temp must be lab-owned.")
        _unredirected(value)
    prefix = Path(sys.prefix).resolve()
    require(sys.prefix != sys.base_prefix and prefix.is_relative_to(lab),
            "Use only a lab-local virtual environment.")
    _unredirected(prefix)
    require(sys.flags.isolated and sys.flags.dont_write_bytecode, "Run Python with -I -B.")


def run(root: Path, seed: int) -> dict:
    import pds_core
    from pdf2image import convert_from_path
    from pds_core.class_metadata import (
        create_class_metadata,
        write_class_metadata_for_class,
    )
    from pds_core.classes import write_class_roster
    from pds_core.publication_storage import verify_publication_manifest
    from pds_core.rosters import create_roster
    from pds_core.school_years import open_school_year
    from pds_core.standards import (
        StandardDefinition,
        StandardsLibrary,
        StandardsProfile,
        write_workspace_standards_library,
    )
    from pds_core.workspace import resolve_workspace_root
    from PIL import ImageDraw

    import scoreform
    from scoreform.academic_result_manifest_generation import (
        generate_academic_result_manifest,
    )
    from scoreform.academic_result_publication import publish_scoreform_academic_results
    from scoreform.academic_result_reader import read_academic_result_manifest
    from scoreform.academic_work_registration import register_scoreform_academic_work
    from scoreform.cli import main
    from scoreform.cli_score import execute_routed_scoring_operation
    from scoreform.layouts import get_layout
    from scoreform.manual_entry import build_manual_result
    from scoreform.results import (
        export_scoreform_result_models,
        load_routed_results_history,
    )
    from scoreform.work_paths import scoreform_work_paths

    for module in (scoreform, pds_core):
        require(Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()),
                "Package imported outside isolated installed environment.")
    require(resolve_workspace_root().resolve() == root, "Core resolved a different root.")
    root.mkdir()
    (root / ".scoreform-synthetic-fixture.json").write_text(
        json.dumps({**MARKER, "seed": seed}, sort_keys=True), encoding="utf-8")
    stamp = datetime(2026, 7, 1, tzinfo=timezone.utc)
    open_school_year(root, YEAR, opened_at=stamp)
    write_class_metadata_for_class(root, create_class_metadata(CLASS_ID, YEAR, created_at=stamp))
    students = [
        {"class_id": CLASS_ID, "student_id": f"{n:04d}", "first_name": "Fictional",
         "last_name": "Same Name" if n <= 2 else f"Learner {n:02d}", "period": "1"}
        for n in range(1, 30)
    ]
    roster_path = write_class_roster(root, create_roster(CLASS_ID, students))
    roster_before = roster_path.read_bytes()
    profile, standard = "synthetic_profile", "synthetic:reading"
    write_workspace_standards_library(root, StandardsLibrary(
        standards=(StandardDefinition(standard_id=standard, code="SYN.1",
                                      source="Fictional fixture", short_name="Reading",
                                      description="A fictional practice standard."),),
        profiles=(StandardsProfile(profile_id=profile, standards=(standard,)),),
    ))
    rng = random.Random(seed)
    choices = ["A", "B", "C", "D"]
    key = {str(q): rng.choice(choices) for q in range(1, 16)}
    assignment = {
        "assignment_id": WORK_ID, "title": "Synthetic Seeded Assessment",
        "question_count": 15, "choices": choices, "layout_id": "standard_15q_abcd_v1",
        "answer_key": key, "standards_profile_id": profile,
        "standards": {str(q): [standard] for q in range(1, 16)},
    }
    source_assignment = root / "synthetic-assignment-input.json"
    source_assignment.write_text(json.dumps(assignment, sort_keys=True), encoding="utf-8")
    paths = scoreform_work_paths(root, CLASS_ID, WORK_ID)
    require(main(["generate", str(source_assignment), "--rosters", str(roster_path)],
                 default_to_menu=False) == 0, "Installed CLI generation failed.")
    require(len(list(paths.individual_templates_dir.glob("*.pdf"))) == 29,
            "Incorrect individual PDF count.")
    layout = get_layout(assignment["layout_id"])
    pages = convert_from_path(paths.class_packet_path, dpi=200)
    require(len(pages) == 29, "Incorrect packet page count.")
    expected = {}
    for index, (student, page) in enumerate(zip(students, pages)):
        responses = {q: rng.choice(choices + ["BLANK"]) for q in range(1, 16)}
        expected[student["student_id"]] = {
            "responses": responses,
            "score": sum(responses[q] == key[str(q)] for q in responses),
        }
        drawer = ImageDraw.Draw(page)
        sx, sy = page.width / layout.img_width, page.height / layout.img_height
        for slot, q in zip(layout.question_slots, range(1, 16)):
            for box in slot.boxes:
                if box.choice == responses[q]:
                    drawer.rectangle((
                        round((box.x + 4) * sx), round((box.y + 4) * sy),
                        round((box.x + box.size - 4) * sx), round((box.y + box.size - 4) * sy),
                    ), fill=(20, 20, 20))
        if index % 7 == 0:
            pages[index] = page.rotate(180)
    returned = root / "synthetic-returned-paper.pdf"
    pages[0].save(returned, "PDF", resolution=200.0, save_all=True, append_images=pages[1:])
    scoring = execute_routed_scoring_operation(returned, workspace_root=root)
    require(scoring.batch is not None and scoring.batch.export_result is not None,
            "Scoring/export did not complete.")
    require(len(scoring.batch.assembly_result.completed_attempts) == 29,
            "Incorrect routed attempt count.")
    require(scoring.batch.export_result.succeeded, "Result publication storage failed.")
    history = load_routed_results_history(paths.results_path)
    require(len(history) == 29, "Expected 29 initial results.")
    for row in history:
        result = row.result
        expectation = expected[result.student_id]
        require(result.score == expectation["score"] and
                {a.question_number: a.selected_answer for a in result.answers} == expectation["responses"],
                f"Score or answer mismatch for synthetic ID {result.student_id}.")
    manual = build_manual_result(class_id=CLASS_ID, assignment=assignment,
                                 student=students[0], responses={q: key[str(q)] for q in range(1,16)})
    exported = export_scoreform_result_models((manual,), workspace_root=root)
    require(exported.succeeded and len(exported.appended_attempts) == 1,
            "Manual successor was not appended.")
    require(len(load_routed_results_history(paths.results_path)) == 30,
            "Prior native attempts were not preserved.")
    register_scoreform_academic_work(root, CLASS_ID, WORK_ID,
                                    academic_intent="summative", lifecycle="active")
    manifest = generate_academic_result_manifest(root, CLASS_ID, WORK_ID)
    reader = read_academic_result_manifest(manifest.content)
    require(len(reader.students) == 29 and sum(len(s.attempts) for s in reader.students) == 30,
            "Published manifest does not preserve complete student/attempt counts.")
    publication = publish_scoreform_academic_results(root, CLASS_ID, WORK_ID, manifest_revision=1)
    require(publication.disposition == "created" and
            verify_publication_manifest(root, publication.publication).read_bytes() == manifest.content,
            "Core publication verification failed.")
    require(roster_path.read_bytes() == roster_before, "ScoreForm modified the Core roster.")
    expectation_bytes = json.dumps({"seed": seed, "key": key, "expected": expected},
                                   sort_keys=True).encode()
    (root / "synthetic-expectations.json").write_bytes(expectation_bytes)
    return {
        "fixture_family": MARKER["fixture_family"], "recipe": "scoreform-29-v1", "seed": seed,
        "core": metadata.version("pds-core"), "scoreform": metadata.version("scoreform"),
        "platform": platform.machine(), "python": platform.python_version(),
        "students": 29, "individual_pdfs": 29, "packet_pages": 29,
        "routed_attempts": 29, "manual_successors": 1, "manifest_students": 29,
        "manifest_attempts": 30, "core_publication": "VERIFIED",
        "semantic_input_sha256": hashlib.sha256(expectation_bytes).hexdigest(),
        "manifest_sha256": manifest.sha256, "roster_unchanged": True,
        "physical": "NOT RUN", "status": "PASS",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--seed", required=True, type=int)
    args = parser.parse_args()
    guard(args.lab, args.workspace)
    receipt = run(args.workspace, args.seed)
    (args.workspace / "synthetic-receipt.json").write_text(
        json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
