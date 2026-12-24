"""Run the Issue #233 / PR #234 6-page physical scan qualification check.

Copies the isolated synthetic workspace into a fresh temporary directory per run
so repeated qualifications never contaminate each other, verifies the executing
ScoreForm source location and optional expected git revision, processes the
scanned PDF through ScoreForm's production routed-scoring pipeline, compares all
observed counts/identities/responses/scores/denominators against
expected_manifest.json, checks physical page 6 orientation, and writes a concise
PASS/FAIL report.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
from pdf2image import convert_from_path

import scoreform
from scoreform.cli_score import execute_routed_scoring_operation
from scoreform.layouts import get_layout
from scoreform.scoring import (
    establish_warped_page_orientation,
    warp_image_for_qr_fallback,
)

QUALIFICATION_MARKER = "ISSUE233_SYNTHETIC_QUALIFICATION_WORKSPACE"


def _verify_executing_source(
    expected_revision: str | None,
) -> tuple[str, str | None, list[str]]:
    """Verify executing scoreform module location and optional git revision."""
    errors: list[str] = []
    source_path = str(Path(scoreform.__file__).resolve()) if scoreform.__file__ else "unknown"
    repo_root = Path(__file__).resolve().parent.parent
    git_revision: str | None = None

    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            git_revision = proc.stdout.strip()
    except OSError:
        git_revision = None

    # Refuse to silently execute an unrelated installed copy when an expected
    # revision is specified.
    if expected_revision is not None:
        normalized_expected = expected_revision.strip().lower()
        if not normalized_expected:
            errors.append("Expected revision must be a non-empty commit SHA or prefix.")
        elif git_revision is None:
            errors.append(
                f"Could not determine git revision to verify expected {expected_revision}."
            )
        elif not git_revision.lower().startswith(normalized_expected):
            errors.append(
                f"Executing git revision {git_revision} does not match expected "
                f"revision {expected_revision}."
            )
        if source_path != "unknown":
            try:
                Path(source_path).resolve().relative_to(repo_root.resolve())
            except ValueError:
                errors.append(
                    f"Executing scoreform source ({source_path}) is outside repository "
                    f"root ({repo_root})."
                )

    return source_path, git_revision, errors


def _inspect_pdf_page_orientation(pdf_path: Path, page_number: int, layout_id: str) -> str:
    """Read-only check reporting the physical orientation observed on one PDF page."""
    try:
        pages = convert_from_path(
            pdf_path,
            first_page=page_number,
            last_page=page_number,
            dpi=200,
        )
        if len(pages) != 1:
            return "not_established"
        bgr = cv2.cvtColor(np.array(pages[0].convert("RGB")), cv2.COLOR_RGB2BGR)
        layout = get_layout(layout_id)
        warped = warp_image_for_qr_fallback(bgr, layout)
        if warped is None:
            return "not_established"
        decision = establish_warped_page_orientation(
            warped,
            layout,
            question_count=5,
        )
        return decision.status
    except Exception:
        return "not_established"


def _validate_manifest_and_observations(
    op,
    manifest: dict,
    *,
    page6_orientation: str | None = None,
) -> tuple[bool, list[str], list[str]]:
    """Validate exact page/attempt counts, duplicates, identities, scores, denominators, and reviews."""
    errors: list[str] = []
    pass_lines: list[str] = []

    expected_pages = manifest.get("pages", [])
    expected_attempts = manifest.get("expected_attempts", {})

    if op.operation_error is not None or op.batch is None:
        errors.append(f"Operation error: {op.operation_error}")
        return False, pass_lines, errors

    review_count = len(op.review.persisted) if op.review is not None else 0
    if review_count:
        errors.append(f"Unexpected review item(s) persisted: {review_count}")
        for item in op.review.persisted:
            errors.append(
                f"  - PDF page {item.source_page_number}: "
                f"{item.metadata.failure_category} ({item.metadata.failure_message})"
            )

    if op.batch.dispatch_result.file_error is not None:
        errors.append(f"Dispatch file error: {op.batch.dispatch_result.file_error}")

    if op.batch.assembly_result.failures:
        errors.append(
            f"Unexpected assembly failure(s): {len(op.batch.assembly_result.failures)}"
        )

    # Collect observed pages while explicitly catching duplicates.
    observed_pages_by_id: dict[str, tuple[int, object]] = {}
    duplicate_page_ids: list[str] = []
    observed_pdf_pages: list[int] = []
    for attempt in op.batch.assembly_result.completed_attempts:
        for obs in attempt.observations:
            pr = obs.page_result
            observed_pdf_pages.append(pr.source_page_number)
            if pr.page_id in observed_pages_by_id:
                duplicate_page_ids.append(pr.page_id)
            else:
                observed_pages_by_id[pr.page_id] = (pr.source_page_number, pr)

    if duplicate_page_ids:
        errors.append(f"Duplicate observed page_id(s): {sorted(set(duplicate_page_ids))}")
    if len(observed_pdf_pages) != len(set(observed_pdf_pages)):
        errors.append(f"Duplicate observed PDF page number(s): {sorted(observed_pdf_pages)}")

    expected_page_ids = {exp["page_id"] for exp in expected_pages}
    unexpected_page_ids = set(observed_pages_by_id) - expected_page_ids
    if unexpected_page_ids:
        errors.append(f"Unexpected observed page_id(s): {sorted(unexpected_page_ids)}")
    if len(observed_pages_by_id) != len(expected_pages):
        errors.append(
            f"Observed page count mismatch: got {len(observed_pages_by_id)}, "
            f"expected {len(expected_pages)}."
        )

    for exp in expected_pages:
        page_errors: list[str] = []
        page_id = exp["page_id"]
        if page_id not in observed_pages_by_id:
            errors.append(
                f"Expected physical page {exp['physical_page']} "
                f"({exp['assignment_id']}, logical {exp['logical_page']}/{exp['total_pages']}) "
                f"was not scored."
            )
            continue
        pdf_page_num, pr = observed_pages_by_id[page_id]
        obs_resp = {str(a.question_number): a.selected_answer for a in pr.answers}  # type: ignore[attr-defined]
        if (
            pr.class_id,  # type: ignore[attr-defined]
            pr.assignment_id,  # type: ignore[attr-defined]
            pr.student_id,  # type: ignore[attr-defined]
            pr.logical_page,  # type: ignore[attr-defined]
            pr.total_pages,  # type: ignore[attr-defined]
        ) != (
            exp["class_id"],
            exp["assignment_id"],
            exp["student_id"],
            exp["logical_page"],
            exp["total_pages"],
        ):
            page_errors.append(
                f"PDF page {pdf_page_num}: identity mismatch "
                f"(got {pr.class_id}/{pr.assignment_id}/{pr.student_id} "  # type: ignore[attr-defined]
                f"p{pr.logical_page}/{pr.total_pages}, "  # type: ignore[attr-defined]
                f"expected {exp['class_id']}/{exp['assignment_id']}/{exp['student_id']} "
                f"p{exp['logical_page']}/{exp['total_pages']})."
            )
        if pr.score != exp["expected_score"] or pr.total_points != exp["expected_total_points"]:  # type: ignore[attr-defined]
            page_errors.append(
                f"PDF page {pdf_page_num} ({exp['assignment_id']}): "
                f"score/denominator mismatch (got {pr.score}/{pr.total_points}, "  # type: ignore[attr-defined]
                f"expected {exp['expected_score']}/{exp['expected_total_points']})."
            )
        if obs_resp != exp["expected_responses"]:
            diffs = [
                f"Q{q}: got {obs_resp.get(q)} expected {v}"
                for q, v in exp["expected_responses"].items()
                if obs_resp.get(q) != v
            ]
            page_errors.append(
                f"PDF page {pdf_page_num} ({exp['assignment_id']}): "
                f"response mismatch: {', '.join(diffs)}"
            )
        if exp.get("recommended_feed_orientation") == "upside_down_180":
            if page6_orientation == "rotated_180":
                pass_lines.append(
                    f"INFO: PDF page {pdf_page_num} confirmed rotated_180 orientation recovery."
                )
            elif page6_orientation == "upright":
                pass_lines.append(
                    f"INFO: PDF page {pdf_page_num} was scanned upright "
                    "(180-degree recovery was NOT exercised on this run)."
                )
            else:
                pass_lines.append(
                    f"INFO: PDF page {pdf_page_num} physical orientation was not independently established."
                )
        if page_errors:
            errors.extend(page_errors)
        else:
            pass_lines.append(
                f"PASS: PDF page {pdf_page_num} -> {exp['assignment_id']} "
                f"({exp['qr_mode']}, logical {exp['logical_page']}/{exp['total_pages']}): "
                f"{pr.score}/{pr.total_points}"  # type: ignore[attr-defined]
            )

    # Collect completed attempts while explicitly catching duplicates and unexpected entries.
    observed_attempts: dict[str, object] = {}
    duplicate_attempts: list[str] = []
    for attempt in op.batch.assembly_result.completed_attempts:
        rr = attempt.routed_result
        if rr.assignment_id in observed_attempts:
            duplicate_attempts.append(rr.assignment_id)
        else:
            observed_attempts[rr.assignment_id] = rr

    if duplicate_attempts:
        errors.append(
            f"Duplicate completed attempt(s) for assignment(s): {sorted(set(duplicate_attempts))}"
        )
    unexpected_attempts = set(observed_attempts) - set(expected_attempts)
    if unexpected_attempts:
        errors.append(f"Unexpected completed attempt(s): {sorted(unexpected_attempts)}")
    if len(observed_attempts) != len(expected_attempts):
        errors.append(
            f"Completed attempt count mismatch: got {len(observed_attempts)}, "
            f"expected {len(expected_attempts)}."
        )

    for assignment_id, exp_att in expected_attempts.items():
        if assignment_id not in observed_attempts:
            errors.append(f"Missing completed attempt for {assignment_id}.")
            continue
        att = observed_attempts[assignment_id]
        if (
            att.student_id != exp_att["student_id"]  # type: ignore[attr-defined]
            or att.score != exp_att["score"]  # type: ignore[attr-defined]
            or att.total_points != exp_att["total_points"]  # type: ignore[attr-defined]
        ):
            errors.append(
                f"Attempt mismatch for {assignment_id}: "
                f"got {att.student_id} {att.score}/{att.total_points}, "  # type: ignore[attr-defined]
                f"expected {exp_att['student_id']} {exp_att['score']}/{exp_att['total_points']}."
            )

    return not errors, pass_lines, errors


def run_qualification(
    package_dir: Path,
    scan_pdf: Path | None = None,
    *,
    expected_revision: str | None = None,
) -> tuple[bool, str]:
    package_root = package_dir.resolve()
    manifest_path = package_root / "expected_manifest.json"
    ws_src = package_root / "workspace"
    reports_dir = package_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = (
        scan_pdf.resolve()
        if scan_pdf is not None
        else (package_root / "scan_inbox" / "issue233_scan.pdf").resolve()
    )

    source_path, git_revision, rev_errors = _verify_executing_source(expected_revision)
    if rev_errors:
        return False, "FAIL: Executing source/revision check failed:\n" + "\n".join(rev_errors)

    if not manifest_path.is_file():
        return False, f"FAIL: Missing expected manifest: {manifest_path}"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("marker") != QUALIFICATION_MARKER:
        return False, "FAIL: Manifest marker mismatch; refusing to run on non-qualification directory."
    if not (ws_src / f"{QUALIFICATION_MARKER}.txt").is_file():
        return False, "FAIL: Workspace marker missing; refusing to touch non-synthetic workspace."
    if not pdf_path.is_file():
        return False, f"FAIL: Scanned PDF not found at: {pdf_path}"

    sf_version = importlib.metadata.version("scoreform")
    lines = [
        "ScoreForm Issue #233 / PR #234 Physical Qualification Report",
        f"ScoreForm version: {sf_version}",
        f"Executing source: {source_path}",
        f"Repository revision: {git_revision or 'unavailable'}",
        f"Scanned PDF: {pdf_path}",
        f"Package directory: {package_root}",
        "",
    ]

    with tempfile.TemporaryDirectory(prefix="scoreform_qual233_") as tmp:
        run_ws = Path(tmp) / "workspace"
        shutil.copytree(ws_src, run_ws)

        op = execute_routed_scoring_operation(pdf_path, workspace_root=run_ws)
        page6_orientation = None
        if op.batch is not None:
            for exp in manifest.get("pages", []):
                if exp.get("recommended_feed_orientation") == "upside_down_180":
                    for attempt in op.batch.assembly_result.completed_attempts:
                        for obs in attempt.observations:
                            if obs.page_result.page_id == exp["page_id"]:
                                page6_orientation = _inspect_pdf_page_orientation(
                                    pdf_path,
                                    obs.page_result.source_page_number,
                                    obs.page_result.layout_id,
                                )

        passed, pass_lines, errors = _validate_manifest_and_observations(
            op, manifest, page6_orientation=page6_orientation
        )

    lines.extend(pass_lines)
    lines.append("")
    if passed:
        lines.append("RESULT: PASS (all 6 pages and 5 assignments verified)")
    else:
        lines.append("RESULT: FAIL")
        lines.extend(errors)

    report = "\n".join(lines)
    (reports_dir / "issue233_qualification_report.txt").write_text(
        report + "\n", encoding="utf-8"
    )
    return passed, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--package-dir",
        type=Path,
        default=Path("local_outputs/issue233_physical_qualification"),
        help="Path to the generated qualification package directory.",
    )
    parser.add_argument(
        "--scan-pdf",
        type=Path,
        default=None,
        help="Optional override path to the scanned 6-page PDF.",
    )
    parser.add_argument(
        "--expected-revision",
        type=str,
        default=None,
        help="Optional expected git commit SHA or prefix to verify before running.",
    )
    args = parser.parse_args(argv)
    passed, report = run_qualification(
        args.package_dir,
        args.scan_pdf,
        expected_revision=args.expected_revision,
    )
    print(report)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
