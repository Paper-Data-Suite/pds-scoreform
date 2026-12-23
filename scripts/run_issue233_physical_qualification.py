"""Run the Issue #233 / PR #234 6-page physical scan qualification check.

Copies the isolated synthetic workspace into a fresh temporary directory per run
so repeated qualifications never contaminate each other, processes the scanned
PDF through ScoreForm's production routed-scoring pipeline, compares all
observed identities/responses/scores against expected_manifest.json, and writes
a concise PASS/FAIL report.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import shutil
import sys
import tempfile
from pathlib import Path

from scoreform.cli_score import execute_routed_scoring_operation

QUALIFICATION_MARKER = "ISSUE233_SYNTHETIC_QUALIFICATION_WORKSPACE"


def run_qualification(package_dir: Path, scan_pdf: Path | None = None) -> tuple[bool, str]:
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

    errors: list[str] = []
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
        f"Scanned PDF: {pdf_path}",
        f"Package directory: {package_root}",
        "",
    ]

    with tempfile.TemporaryDirectory(prefix="scoreform_qual233_") as tmp:
        run_ws = Path(tmp) / "workspace"
        shutil.copytree(ws_src, run_ws)

        op = execute_routed_scoring_operation(pdf_path, workspace_root=run_ws)
        if op.operation_error is not None or op.batch is None:
            report = "\n".join([*lines, f"FAIL: Operation error: {op.operation_error}"])
            (reports_dir / "issue233_qualification_report.txt").write_text(
                report + "\n", encoding="utf-8"
            )
            return False, report

        review_count = len(op.review.persisted) if op.review is not None else 0
        if review_count:
            errors.append(f"Unexpected review item(s) persisted: {review_count}")
            for item in op.review.persisted:  # type: ignore[union-attr]
                errors.append(
                    f"  - PDF page {item.source_page_number}: "
                    f"{item.metadata.failure_category} ({item.metadata.failure_message})"
                )

        observed_pages: dict[str, tuple[int, object]] = {}
        for attempt in op.batch.assembly_result.completed_attempts:
            for obs in attempt.observations:
                pr = obs.page_result
                observed_pages[pr.page_id] = (pr.source_page_number, pr)

        expected_pages = manifest["pages"]
        for exp in expected_pages:
            page_id = exp["page_id"]
            if page_id not in observed_pages:
                errors.append(
                    f"Expected physical page {exp['physical_page']} "
                    f"({exp['assignment_id']}, logical {exp['logical_page']}/{exp['total_pages']}) "
                    f"was not scored."
                )
                continue
            pdf_page_num, pr = observed_pages[page_id]
            obs_resp = {str(a.question_number): a.selected_answer for a in pr.answers}  # type: ignore[attr-defined]
            if (pr.assignment_id, pr.student_id, pr.logical_page) != (  # type: ignore[attr-defined]
                exp["assignment_id"],
                exp["student_id"],
                exp["logical_page"],
            ):
                errors.append(
                    f"PDF page {pdf_page_num}: identity mismatch "
                    f"(got {pr.assignment_id}/{pr.student_id} p{pr.logical_page}, "  # type: ignore[attr-defined]
                    f"expected {exp['assignment_id']}/{exp['student_id']} p{exp['logical_page']})."
                )
            if pr.score != exp["expected_score"] or pr.total_points != exp["expected_total_points"]:  # type: ignore[attr-defined]
                errors.append(
                    f"PDF page {pdf_page_num} ({exp['assignment_id']}): "
                    f"score mismatch (got {pr.score}/{pr.total_points}, "  # type: ignore[attr-defined]
                    f"expected {exp['expected_score']}/{exp['expected_total_points']})."
                )
            if obs_resp != exp["expected_responses"]:
                diffs = [
                    f"Q{q}: got {obs_resp.get(q)} expected {v}"
                    for q, v in exp["expected_responses"].items()
                    if obs_resp.get(q) != v
                ]
                errors.append(
                    f"PDF page {pdf_page_num} ({exp['assignment_id']}): "
                    f"response mismatch: {', '.join(diffs)}"
                )
            else:
                lines.append(
                    f"PASS: PDF page {pdf_page_num} -> {exp['assignment_id']} "
                    f"({exp['qr_mode']}, logical {exp['logical_page']}/{exp['total_pages']}): "
                    f"{pr.score}/{pr.total_points}"  # type: ignore[attr-defined]
                )

        # Verify completed multi-page & single-page attempts
        observed_attempts = {
            a.routed_result.assignment_id: a.routed_result
            for a in op.batch.assembly_result.completed_attempts
        }
        for assignment_id, exp_att in manifest["expected_attempts"].items():
            if assignment_id not in observed_attempts:
                errors.append(f"Missing completed attempt for {assignment_id}.")
                continue
            att = observed_attempts[assignment_id]
            if att.student_id != exp_att["student_id"] or att.score != exp_att["score"]:
                errors.append(
                    f"Attempt mismatch for {assignment_id}: "
                    f"got {att.student_id} {att.score}/{att.total_points}, "
                    f"expected {exp_att['student_id']} {exp_att['score']}/{exp_att['total_points']}."
                )

    lines.append("")
    if errors:
        lines.append("RESULT: FAIL")
        lines.extend(errors)
        passed = False
    else:
        lines.append("RESULT: PASS (all 6 pages and 5 assignments verified)")
        passed = True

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
    args = parser.parse_args(argv)
    passed, report = run_qualification(args.package_dir, args.scan_pdf)
    print(report)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
