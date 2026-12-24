"""Negative and safety regression tests for Issue #233 physical qualification utilities."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.generate_issue233_physical_qualification as gen_pkg
import scripts.run_issue233_physical_qualification as run_pkg


def _synthetic_manifest_and_op():
    """Build a valid 6-page / 5-assignment synthetic manifest and matching mock op."""
    pages_spec = [
        (1, "std15_hist_l", "qual_stu_1", "pg_1", 1, 1, 15, 4),
        (2, "std15_prop_m", "qual_stu_2", "pg_2", 1, 1, 15, 4),
        (3, "cmp25_hist_l", "qual_stu_3", "pg_3", 1, 1, 25, 7),
        (4, "cmp25_prop_m", "qual_stu_4", "pg_4", 1, 1, 25, 7),
        (5, "std20_mp_prop_m", "qual_stu_5", "pg_5", 1, 2, 15, 4),
        (6, "std20_mp_prop_m", "qual_stu_5", "pg_6", 2, 2, 5, 2),
    ]
    manifest_pages = []
    attempts_map: dict[str, list] = {}
    for phys, aid, sid, pid, lp, tp, total_pts, score in pages_spec:
        resps = {str(q): "A" for q in range(1, total_pts + 1)}
        manifest_pages.append(
            {
                "physical_page": phys,
                "class_id": "qual_233",
                "assignment_id": aid,
                "student_id": sid,
                "page_id": pid,
                "route_id": f"rt_{phys}",
                "logical_page": lp,
                "total_pages": tp,
                "qr_mode": "proposed_M_dual_qr",
                "recommended_feed_orientation": "upside_down_180" if phys == 6 else "upright",
                "expected_responses": resps,
                "expected_score": score,
                "expected_total_points": total_pts,
            }
        )
        answers = tuple(
            SimpleNamespace(question_number=q, selected_answer="A")
            for q in range(1, total_pts + 1)
        )
        pr = SimpleNamespace(
            class_id="qual_233",
            assignment_id=aid,
            student_id=sid,
            page_id=pid,
            logical_page=lp,
            total_pages=tp,
            source_page_number=phys,
            layout_id="standard_15q_abcd_v1",
            score=score,
            total_points=total_pts,
            answers=answers,
        )
        attempts_map.setdefault(aid, []).append(SimpleNamespace(page_result=pr))

    expected_attempts = {
        "std15_hist_l": {"student_id": "qual_stu_1", "score": 4, "total_points": 15},
        "std15_prop_m": {"student_id": "qual_stu_2", "score": 4, "total_points": 15},
        "cmp25_hist_l": {"student_id": "qual_stu_3", "score": 7, "total_points": 25},
        "cmp25_prop_m": {"student_id": "qual_stu_4", "score": 7, "total_points": 25},
        "std20_mp_prop_m": {"student_id": "qual_stu_5", "score": 6, "total_points": 20},
    }
    completed = []
    for aid, obs_list in attempts_map.items():
        ea = expected_attempts[aid]
        rr = SimpleNamespace(
            assignment_id=aid,
            student_id=ea["student_id"],
            score=ea["score"],
            total_points=ea["total_points"],
        )
        completed.append(SimpleNamespace(routed_result=rr, observations=tuple(obs_list)))

    manifest = {
        "marker": run_pkg.QUALIFICATION_MARKER,
        "pages": manifest_pages,
        "expected_attempts": expected_attempts,
    }
    op = SimpleNamespace(
        operation_error=None,
        review=SimpleNamespace(persisted=()),
        batch=SimpleNamespace(
            dispatch_result=SimpleNamespace(file_error=None),
            assembly_result=SimpleNamespace(
                completed_attempts=tuple(completed),
                failures=(),
            ),
        ),
    )
    return manifest, op


def test_runner_accepts_valid_manifest_and_reports_orientation() -> None:
    manifest, op = _synthetic_manifest_and_op()
    passed, pass_lines, errors = run_pkg._validate_manifest_and_observations(
        op, manifest, page6_orientation="rotated_180"
    )
    assert passed is True
    assert errors == []
    assert any("rotated_180" in line for line in pass_lines)
    assert sum(line.startswith("PASS:") for line in pass_lines) == 6


def test_runner_rejects_wrong_attempt_denominator_99() -> None:
    manifest, op = _synthetic_manifest_and_op()
    # Exact independent review defect: assignment denominator set to 99.
    op.batch.assembly_result.completed_attempts[0].routed_result.total_points = 99
    passed, _pass_lines, errors = run_pkg._validate_manifest_and_observations(op, manifest)
    assert passed is False
    assert any("4/99" in err and "4/15" in err for err in errors)


def test_runner_rejects_missing_page_duplicate_page_and_unexpected_attempt() -> None:
    # 1. Missing page
    manifest, op = _synthetic_manifest_and_op()
    op.batch.assembly_result.completed_attempts = (
        op.batch.assembly_result.completed_attempts[:-1]
    )
    passed, _lines, errors = run_pkg._validate_manifest_and_observations(op, manifest)
    assert passed is False
    assert any("was not scored" in err for err in errors)

    # 2. Duplicate observed page
    manifest, op = _synthetic_manifest_and_op()
    first_att = op.batch.assembly_result.completed_attempts[0]
    first_att.observations = (first_att.observations[0], first_att.observations[0])
    passed, _lines, errors = run_pkg._validate_manifest_and_observations(op, manifest)
    assert passed is False
    assert any("Duplicate observed page_id" in err for err in errors)

    # 3. Unexpected extra attempt
    manifest, op = _synthetic_manifest_and_op()
    extra = SimpleNamespace(
        routed_result=SimpleNamespace(
            assignment_id="unexpected_quiz",
            student_id="other_stu",
            score=1,
            total_points=1,
        ),
        observations=(),
    )
    op.batch.assembly_result.completed_attempts = (
        *op.batch.assembly_result.completed_attempts,
        extra,
    )
    passed, _lines, errors = run_pkg._validate_manifest_and_observations(op, manifest)
    assert passed is False
    assert any("Unexpected completed attempt" in err for err in errors)


def test_runner_verifies_identity_mismatch_suppresses_pass_line() -> None:
    manifest, op = _synthetic_manifest_and_op()
    op.batch.assembly_result.completed_attempts[0].observations[0].page_result.student_id = "wrong_student"
    passed, pass_lines, errors = run_pkg._validate_manifest_and_observations(op, manifest)
    assert passed is False
    assert any("identity mismatch" in err for err in errors)
    # Must NOT emit PASS for the mismatched page!
    assert not any("std15_hist_l" in line and line.startswith("PASS:") for line in pass_lines)


def test_runner_rejects_mismatched_expected_revision(tmp_path: Path) -> None:
    passed, report = run_pkg.run_qualification(
        tmp_path, expected_revision="deadbeef0000"
    )
    assert passed is False
    assert "does not match expected revision" in report


def test_generator_refuses_to_overwrite_unrelated_directory_with_sentinel(
    tmp_path: Path,
) -> None:
    sentinel = tmp_path / "important_user_file.txt"
    sentinel.write_text("do not delete me", encoding="utf-8")

    with pytest.raises(ValueError, match="not a recognized Issue #233"):
        gen_pkg.generate_package(tmp_path, overwrite=True)

    assert sentinel.is_file()
    assert sentinel.read_text(encoding="utf-8") == "do not delete me"


def test_generator_overwrite_preserves_scan_inbox_and_reports(tmp_path: Path) -> None:
    gen_pkg.generate_package(tmp_path, overwrite=False)
    scan_sentinel = tmp_path / "scan_inbox" / "owner_scan.pdf"
    report_sentinel = tmp_path / "reports" / "prior_report.txt"
    scan_sentinel.write_bytes(b"%PDF-1.4\n%owner-scan\n")
    report_sentinel.write_text("keep me", encoding="utf-8")

    gen_pkg.generate_package(tmp_path, overwrite=True)

    assert scan_sentinel.read_bytes() == b"%PDF-1.4\n%owner-scan\n"
    assert report_sentinel.read_text(encoding="utf-8") == "keep me"
    assert (tmp_path / "printable" / "issue233_physical_qualification_6pages.pdf").is_file()
