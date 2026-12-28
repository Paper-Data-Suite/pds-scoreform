"""End-to-end synthetic qualification tests for Issue #233 / PR #234."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import qrcode
from pds_core.pds2 import serialize_pds2_payload
from pds_core.routing_models import PDS2_SCHEMA, RouteLocator
from pds_core.scan_retention import retain_source_scan
from PIL import Image

import scoreform.menu_scan_review as menu_review
import scoreform.menu_scoring as menu_scoring
import scoreform.pds2_scan_dispatch as scan_dispatch
from scoreform.answer_sheet_persistence import (
    transition_answer_sheet_issuance,
    write_answer_sheet_record_set,
)
from scoreform.answer_sheet_records import build_answer_sheet_record_set
from scoreform.answer_sheet_routes import (
    build_answer_sheet_route_set,
    persist_answer_sheet_route_set,
)
from scoreform.assignment_context import AssignmentContextSession
from scoreform.cli_score import execute_routed_scoring_operation
from scoreform.layouts import AnswerSheetLayout, get_layout
from scoreform.module_errors import ScoreFormPageScoringError
from scoreform.qr_zxing_fallback import QrZxingDecodeResult
from scoreform.scan_duplicate_preflight import (
    check_duplicate_scan_batch,
    check_duplicate_scan_content,
    format_duplicate_scan_warning,
)
from scoreform.scan_review_resolution import discover_scan_review_items
from scoreform.scoring import score_image
from scoreform.templates import render_registered_answer_sheet_pdf
from scoreform.work_paths import scoreform_work_paths, scoreform_work_ref


def _deterministic_route_id_generator(seed: str):
    """Yield reproducible distinct PDS2 route IDs for deterministic tests."""
    counter = 0

    def _next_id() -> str:
        nonlocal counter
        counter += 1
        digest = hashlib.sha256(f"{seed}:{counter:04d}".encode("utf-8")).hexdigest()[:32]
        return f"rt_{digest}"

    return _next_id


def _assert_single_completed_attempt(op, *, route_id: str, context: str):
    """Assert exactly one completed attempt with full diagnostics on failure."""
    assert op.batch is not None, f"{context} (route={route_id}): batch was None (op_error={op.operation_error})"
    completed = op.batch.assembly_result.completed_attempts
    if len(completed) != 1:
        page_diags = [
            (
                p.source_page_number,
                p.failure_stage,
                p.decode_method,
                type(p.error).__name__ if p.error else None,
                str(p.error) if p.error else None,
            )
            for p in op.batch.dispatch_result.pages
        ]
        review_diags = (
            [
                (r.source_page_number, r.metadata.failure_category, r.metadata.failure_message)
                for r in op.review.persisted
            ]
            if op.review is not None
            else []
        )
        pytest.fail(
            f"{context} (route={route_id}): expected 1 completed attempt, got {len(completed)}. "
            f"page_diags={page_diags}, review_diags={review_diags}"
        )
    return completed[0]


def _render_historical_single_l_qr_to_bgr(
    tmp_path: Path,
    assignment: dict,
    student: dict,
    route,
    layout: AnswerSheetLayout,
    *,
    dpi: int = 200,
) -> np.ndarray:
    """Render an authentic historical single-QR ERROR_CORRECT_L vector PDF and rasterize it."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas as rl_canvas

    from scripts.generate_issue233_physical_qualification import (
        _draw_historical_single_l_qr_page,
    )

    pdf_path = tmp_path / f"hist_vec_{layout.layout_id}_{route.locator.route_id}.pdf"
    c = rl_canvas.Canvas(str(pdf_path), pagesize=letter)
    c.setFillColorRGB(0, 0, 0)
    c.setStrokeColorRGB(0, 0, 0)
    _draw_historical_single_l_qr_page(c, assignment, student, route, layout)
    c.showPage()
    c.save()
    return _render_pdf_pages_to_bgr(pdf_path, dpi=dpi)[0]


def _setup_workspace_assignment(
    tmp_path: Path,
    *,
    class_id: str = "cls_qual",
    assignment_id: str = "quiz_qual",
    layout_id: str = "standard_15q_abcd_v1",
    question_count: int = 15,
    student_ids: tuple[str, ...] = ("stu_01",),
    route_id_seed: str | None = None,
    explicit_route_ids: tuple[str, ...] | None = None,
):
    """Create a real ScoreForm workspace with registered answer sheets."""
    paths = scoreform_work_paths(tmp_path, class_id, assignment_id)
    paths.assignment_path.parent.mkdir(parents=True, exist_ok=True)
    choices = ["A", "B", "C", "D"]
    answer_key = {str(q): choices[(q - 1) % 4] for q in range(1, question_count + 1)}
    assignment = {
        "assignment_id": assignment_id,
        "title": "Synthetic Qualification Quiz",
        "question_count": question_count,
        "choices": choices,
        "layout_id": layout_id,
        "answer_key": answer_key,
        "standards": {str(q): [] for q in range(1, question_count + 1)},
    }
    paths.assignment_path.write_text(json.dumps(assignment, indent=2), encoding="utf-8")

    roster_lines = ["class_id,student_id,last_name,first_name,period"]
    students = []
    for index, student_id in enumerate(student_ids, start=1):
        student = {
            "class_id": class_id,
            "student_id": student_id,
            "last_name": f"Student{index}",
            "first_name": "Synthetic",
            "period": "1",
        }
        students.append(student)
        roster_lines.append(
            f"{class_id},{student_id},Student{index},Synthetic,1"
        )
    paths.roster_path.parent.mkdir(parents=True, exist_ok=True)
    paths.roster_path.write_text("\n".join(roster_lines) + "\n", encoding="utf-8")

    route_gen = (
        _deterministic_route_id_generator(route_id_seed)
        if route_id_seed is not None
        else None
    )
    explicit_iter = iter(explicit_route_ids) if explicit_route_ids is not None else None
    routes_by_student = {}
    for index, student in enumerate(students, start=1):
        student_id = student["student_id"]
        records = build_answer_sheet_record_set(
            class_id,
            assignment,
            student,
            generation_id=f"gen_{index:032x}",
            artifact_id=f"art_{index:032x}",
            output_kind="individual_pdf",
            reason="initial",
        )
        write_answer_sheet_record_set(tmp_path, paths.work_ref, records)
        if explicit_iter is not None:
            route_set = build_answer_sheet_route_set(
                paths.work_ref,
                records,
                route_id_generator=lambda: next(explicit_iter),
            )
        elif route_gen is not None:
            route_set = build_answer_sheet_route_set(
                paths.work_ref,
                records,
                route_id_generator=route_gen,
            )
        else:
            route_set = build_answer_sheet_route_set(paths.work_ref, records)
        persisted_routes = persist_answer_sheet_route_set(
            tmp_path, paths.work_ref, records, route_set
        )
        transition_answer_sheet_issuance(
            tmp_path,
            paths.work_ref,
            records.issuance.issuance_id,
            expected_revision=1,
            new_status="issued",
            timestamp=records.issuance.lifecycle.updated_at,
        )
        routes_by_student[student_id] = persisted_routes.routes

    return assignment, students, routes_by_student


def _render_pdf_pages_to_bgr(pdf_path: Path, *, dpi: int = 200) -> list[np.ndarray]:
    from pdf2image import convert_from_path

    pages = convert_from_path(pdf_path, dpi=dpi)
    return [cv2.cvtColor(np.array(page.convert("RGB")), cv2.COLOR_RGB2BGR) for page in pages]


def _mark_sheet_answers(
    img: np.ndarray,
    layout: AnswerSheetLayout,
    *,
    question_start: int,
    question_end: int,
    responses: dict[int, str],
) -> np.ndarray:
    """Fill choice boxes on a rendered image in template-proportional coordinates."""
    marked = img.copy()
    h, w = marked.shape[:2]
    sx = w / float(layout.img_width)
    sy = h / float(layout.img_height)

    for slot, q_num in zip(layout.question_slots, range(question_start, question_end + 1)):
        choice = responses.get(q_num, "BLANK")
        if choice == "BLANK":
            continue
        targets = ("A", "B") if choice == "AMBIGUOUS" else (choice,)
        for box in slot.boxes:
            if box.choice in targets:
                x1 = int(round((box.x + 4) * sx))
                y1 = int(round((box.y + 4) * sy))
                x2 = int(round((box.x + box.size - 4) * sx))
                y2 = int(round((box.y + box.size - 4) * sy))
                cv2.rectangle(marked, (x1, y1), (x2, y2), (20, 20, 20), -1)
    return marked


def _paint_qr_onto_region(
    img: np.ndarray,
    layout: AnswerSheetLayout,
    payload: str,
    *,
    secondary: bool = False,
    error_correction: int = qrcode.constants.ERROR_CORRECT_M,
) -> np.ndarray:
    out = img.copy()
    h, w = out.shape[:2]
    sx = w / float(layout.img_width)
    sy = h / float(layout.img_height)
    rx = layout.secondary_qr_x if secondary else layout.qr_x
    ry = layout.secondary_qr_y if secondary else layout.qr_y
    rsize = layout.secondary_qr_size if secondary else layout.qr_size
    x1 = int(round(rx * sx))
    y1 = int(round(ry * sy))
    x2 = int(round((rx + rsize) * sx))
    y2 = int(round((ry + rsize) * sy))
    qr = qrcode.QRCode(
        version=1,
        error_correction=error_correction,
        box_size=10,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    qr_pil = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_arr = cv2.resize(
        np.array(qr_pil, dtype=np.uint8),
        (x2 - x1, y2 - y1),
        interpolation=cv2.INTER_NEAREST,
    )
    out[y1:y2, x1:x2] = cv2.cvtColor(qr_arr, cv2.COLOR_RGB2BGR)
    return out


def _obliterate_qr_region(
    img: np.ndarray,
    layout: AnswerSheetLayout,
    *,
    secondary: bool = False,
    fill: int = 255,
) -> np.ndarray:
    out = img.copy()
    h, w = out.shape[:2]
    sx = w / float(layout.img_width)
    sy = h / float(layout.img_height)
    rx = layout.secondary_qr_x if secondary else layout.qr_x
    ry = layout.secondary_qr_y if secondary else layout.qr_y
    rsize = layout.secondary_qr_size if secondary else layout.qr_size
    x1 = int(round((rx - 8) * sx))
    y1 = int(round((ry - 8) * sy))
    x2 = int(round((rx + rsize + 8) * sx))
    y2 = int(round((ry + rsize + 8) * sy))
    out[max(0, y1) : min(h, y2), max(0, x1) : min(w, x2)] = fill
    return out


def _save_bgr_pages_as_pdf(pages: list[np.ndarray], pdf_path: Path) -> Path:
    pil_pages = [
        Image.fromarray(cv2.cvtColor(page, cv2.COLOR_BGR2RGB)) for page in pages
    ]
    pil_pages[0].save(
        pdf_path,
        "PDF",
        resolution=200.0,
        save_all=True,
        append_images=pil_pages[1:],
    )
    return pdf_path


def _mixed_responses(question_count: int) -> dict[int, str]:
    """Build a realistic nonuniform response pattern with correct, wrong, blank, and ambiguous."""
    pattern = ("A", "C", "B", "D", "BLANK", "AMBIGUOUS", "B", "A")
    return {
        q: pattern[(q - 1) % len(pattern)] for q in range(1, question_count + 1)
    }


def _expected_score(answer_key: dict[str, str], responses: dict[int, str]) -> int:
    return sum(
        1 for q, resp in responses.items() if resp == answer_key[str(q)]
    )


@pytest.mark.parametrize(
    ("layout_id", "question_count"),
    (
        ("standard_15q_abcd_v1", 15),
        ("compact_25q_abcd_v1", 25),
    ),
)
def test_blocker_a_upright_and_rotated_sheets_produce_identical_scores_and_answers(
    tmp_path: Path,
    layout_id: str,
    question_count: int,
) -> None:
    """End-to-end production pipeline: upright, 180-rotated, destroyed primary, historical L-level, and blank."""
    # Pin the exact route_id that previously exposed INTER_NEAREST resampling failure
    # under OpenCV-only decoding (both 4.13.0.92 and 5.1.0.95) when rotated 180 degrees.
    assignment, students, routes_by_student = _setup_workspace_assignment(
        tmp_path,
        layout_id=layout_id,
        question_count=question_count,
        explicit_route_ids=("rt_47f821e7c9c32f1533b47cbefd90e285",),
    )
    layout = get_layout(layout_id)
    student = students[0]
    routes = routes_by_student[student["student_id"]]
    route_id = routes[0].locator.route_id
    rendered_pdf = tmp_path / f"rendered_{layout_id}.pdf"
    render_registered_answer_sheet_pdf(rendered_pdf, assignment, ((student, routes),))
    base_img = _render_pdf_pages_to_bgr(rendered_pdf)[0]

    responses = _mixed_responses(question_count)
    expected_total = _expected_score(assignment["answer_key"], responses)
    marked_upright = _mark_sheet_answers(
        base_img,
        layout,
        question_start=1,
        question_end=question_count,
        responses=responses,
    )

    # 1. Upright baseline
    upright_png = tmp_path / f"upright_{layout_id}.png"
    assert cv2.imwrite(str(upright_png), marked_upright)
    op_upright = execute_routed_scoring_operation(upright_png, workspace_root=tmp_path)
    assert op_upright.batch is not None
    assert len(op_upright.batch.assembly_result.completed_attempts) == 1
    upright_attempt = op_upright.batch.assembly_result.completed_attempts[0]
    upright_page = upright_attempt.observations[0].page_result
    assert upright_page.score == expected_total
    assert {a.question_number: a.selected_answer for a in upright_page.answers} == responses

    # 2. Identical sheet rotated 180 degrees
    rotated_png = tmp_path / f"rotated180_{layout_id}.png"
    assert cv2.imwrite(str(rotated_png), cv2.rotate(marked_upright, cv2.ROTATE_180))
    op_rotated = execute_routed_scoring_operation(rotated_png, workspace_root=tmp_path)
    assert op_rotated.batch is not None
    assert len(op_rotated.batch.assembly_result.completed_attempts) == 1
    rot_page = op_rotated.batch.assembly_result.completed_attempts[0].observations[0].page_result
    assert rot_page.score == upright_page.score
    assert rot_page.answers == upright_page.answers
    assert rot_page.student_id == upright_page.student_id
    assert rot_page.page_id == upright_page.page_id

    # 3. Rotated 180 degrees with destroyed primary QR (secondary QR only)
    no_primary_rot = cv2.rotate(
        _obliterate_qr_region(marked_upright, layout, secondary=False, fill=0),
        cv2.ROTATE_180,
    )
    no_primary_png = tmp_path / f"rot_no_primary_{layout_id}.png"
    assert cv2.imwrite(str(no_primary_png), no_primary_rot)
    op_no_primary = execute_routed_scoring_operation(no_primary_png, workspace_root=tmp_path)
    assert op_no_primary.batch is not None
    assert len(op_no_primary.batch.assembly_result.completed_attempts) == 1
    np_page = op_no_primary.batch.assembly_result.completed_attempts[0].observations[0].page_result
    assert np_page.score == upright_page.score
    assert np_page.answers == upright_page.answers

    # 4. Rotated 180 degrees authentic historical single-QR vector PDF
    # (ERROR_CORRECT_L, single primary QR, no secondary QR — avoids synthetic
    # INTER_NEAREST bitmap resampling artifacts).
    historical_base = _render_historical_single_l_qr_to_bgr(
        tmp_path, assignment, student, routes[0], layout
    )
    historical = _mark_sheet_answers(
        historical_base,
        layout,
        question_start=1,
        question_end=question_count,
        responses=responses,
    )
    hist_rot_png = tmp_path / f"rot_historical_{layout_id}.png"
    assert cv2.imwrite(str(hist_rot_png), cv2.rotate(historical, cv2.ROTATE_180))
    op_hist = execute_routed_scoring_operation(hist_rot_png, workspace_root=tmp_path)
    hist_attempt = _assert_single_completed_attempt(
        op_hist,
        route_id=route_id,
        context=f"historical single-QR 180-deg vector PDF ({layout_id})",
    )
    hist_page = hist_attempt.observations[0].page_result
    assert hist_page.score == upright_page.score
    assert hist_page.answers == upright_page.answers

    # 5. Completely blank sheet rotated 180 degrees preserves legitimate blanks
    blank_rot_png = tmp_path / f"blank_rot_{layout_id}.png"
    assert cv2.imwrite(str(blank_rot_png), cv2.rotate(base_img, cv2.ROTATE_180))
    op_blank = execute_routed_scoring_operation(blank_rot_png, workspace_root=tmp_path)
    assert op_blank.batch is not None
    assert len(op_blank.batch.assembly_result.completed_attempts) == 1
    blank_page = op_blank.batch.assembly_result.completed_attempts[0].observations[0].page_result
    assert blank_page.score == 0
    assert all(a.selected_answer == "BLANK" for a in blank_page.answers)


def test_blocker_a_uncertain_and_contradictory_orientation_fail_closed() -> None:
    layout = get_layout("standard_15q_abcd_v1")
    answer_key = {q: "A" for q in range(1, 16)}

    # Insufficient orientation evidence: 4 registration marks on blank white canvas, no QR, no boxes.
    blank_canvas = np.full((layout.img_height, layout.img_width, 3), 255, dtype=np.uint8)
    for x, y in layout.registration_marks:
        cv2.rectangle(
            blank_canvas,
            (x, y),
            (x + layout.registration_size, y + layout.registration_size),
            (0, 0, 0),
            -1,
        )
    with pytest.raises(ScoreFormPageScoringError) as exc_info:
        score_image(
            blank_canvas,
            answer_key,
            question_count=15,
            layout=layout,
            write_diagnostics=False,
            raise_on_failure=True,
            require_orientation=True,
        )
    assert exc_info.value.diagnostic_code == "orientation_uncertain"

    # Contradictory orientation evidence: valid QR in upright slot AND another QR in 180-degree slot.
    payload = serialize_pds2_payload(
        RouteLocator(
            schema=PDS2_SCHEMA,
            work=scoreform_work_ref("cls_qual", "quiz_qual"),
            route_id="rt_" + "1" * 32,
        )
    )
    contradictory = _paint_qr_onto_region(blank_canvas, layout, payload, secondary=False)
    contradictory = cv2.rotate(contradictory, cv2.ROTATE_180)
    contradictory = _paint_qr_onto_region(contradictory, layout, payload, secondary=False)
    with pytest.raises(ScoreFormPageScoringError) as exc_info2:
        score_image(
            contradictory,
            answer_key,
            question_count=15,
            layout=layout,
            write_diagnostics=False,
            raise_on_failure=True,
            expected_qr_payload=payload,
            require_orientation=True,
        )
    assert exc_info2.value.diagnostic_code == "orientation_contradictory"


def test_blocker_b_conflicting_dual_qr_never_auto_scores_or_persists(
    tmp_path: Path,
) -> None:
    """Real synthetic dual-QR conflict tests: upright, rotated 180, malformed secondary, and OpenCV-only."""
    assignment, students, routes_by_student = _setup_workspace_assignment(
        tmp_path,
        layout_id="standard_15q_abcd_v1",
        question_count=15,
        student_ids=("stu_a", "stu_b"),
    )
    layout = get_layout("standard_15q_abcd_v1")
    route_a = routes_by_student["stu_a"][0]
    route_b = routes_by_student["stu_b"][0]

    pdf_a = tmp_path / "sheet_a.pdf"
    render_registered_answer_sheet_pdf(pdf_a, assignment, ((students[0], (route_a,)),))
    base_a = _render_pdf_pages_to_bgr(pdf_a)[0]

    # 1. Conflicting primary (A) and secondary (B) — upright
    conflict_ab = _paint_qr_onto_region(base_a, layout, route_b.payload_text, secondary=True)
    conflict_ab_png = tmp_path / "conflict_ab.png"
    assert cv2.imwrite(str(conflict_ab_png), conflict_ab)
    op_ab = execute_routed_scoring_operation(conflict_ab_png, workspace_root=tmp_path)
    assert op_ab.batch is not None
    assert op_ab.batch.assembly_result.completed_attempts == ()
    assert op_ab.batch.dispatch_result.dispatch_success_count == 0
    assert op_ab.review is not None and len(op_ab.review.persisted) == 1
    assert op_ab.review.persisted[0].metadata.failure_category == "payload_unreadable"

    # 2. Conflicting primary (A) and secondary (B) — rotated 180 degrees
    conflict_rot_png = tmp_path / "conflict_ab_rot180.png"
    assert cv2.imwrite(str(conflict_rot_png), cv2.rotate(conflict_ab, cv2.ROTATE_180))
    op_rot = execute_routed_scoring_operation(conflict_rot_png, workspace_root=tmp_path)
    assert op_rot.batch is not None
    assert op_rot.batch.assembly_result.completed_attempts == ()
    assert op_rot.batch.dispatch_result.dispatch_success_count == 0

    # 3. Valid primary (A) + readable malformed identity in secondary slot
    malformed_sec = _paint_qr_onto_region(
        base_a, layout, "MALFORMED_NOT_PDS2_IDENTITY", secondary=True
    )
    malformed_png = tmp_path / "conflict_malformed_sec.png"
    assert cv2.imwrite(str(malformed_png), malformed_sec)
    op_mal = execute_routed_scoring_operation(malformed_png, workspace_root=tmp_path)
    assert op_mal.batch is not None
    assert op_mal.batch.assembly_result.completed_attempts == ()
    assert op_mal.batch.dispatch_result.dispatch_success_count == 0

    # Confirm no results.csv was created by any conflicting scan.
    results_csv = scoreform_work_paths(tmp_path, "cls_qual", "quiz_qual").results_path
    assert not results_csv.exists()


def _block_all_zxing(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Block every ZXing import/call site so tests are strictly OpenCV-only."""
    import importlib

    import scoreform.qr_zxing_fallback as zx_fallback
    import scoreform.qr_zxing_recovery as zx_recovery
    import scoreform.scoring as scoring_module

    blocked_calls: list[str] = []

    def _unavailable(label: str):
        def _stub(*_args, **_kwargs):
            blocked_calls.append(label)
            return QrZxingDecodeResult("unavailable")

        return _stub

    monkeypatch.setattr(
        scan_dispatch, "decode_qr_with_zxing", _unavailable("dispatch.decode")
    )
    monkeypatch.setattr(
        scan_dispatch,
        "recover_qr_with_zxing",
        lambda *_a, **_k: (
            blocked_calls.append("dispatch.recover")
            or zx_recovery.QrZxingRecoveryResult("unavailable")
        ),
    )
    monkeypatch.setattr(
        scoring_module, "decode_qr_with_zxing", _unavailable("scoring.decode")
    )
    monkeypatch.setattr(
        zx_recovery, "decode_qr_with_zxing", _unavailable("recovery.decode")
    )
    monkeypatch.setattr(
        zx_fallback, "decode_qr_with_zxing", _unavailable("fallback.decode")
    )

    real_import_module = importlib.import_module

    def _forbid_zxingcpp(name: str, *args, **kwargs):
        if name == "zxingcpp" or name.startswith("zxingcpp."):
            raise AssertionError("Native zxingcpp must never be imported in OpenCV-only tests")
        return real_import_module(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", _forbid_zxingcpp)
    monkeypatch.setattr(zx_fallback, "import_module", _forbid_zxingcpp)
    return blocked_calls


def test_optical_degradations_skew_shadow_jpeg_and_opencv_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify real skewed, shadowed, and JPEG-compressed sheets recover strictly with OpenCV only."""
    assignment, students, routes_by_student = _setup_workspace_assignment(
        tmp_path,
        layout_id="standard_15q_abcd_v1",
        question_count=10,
        student_ids=("stu_01", "stu_02"),
    )
    layout = get_layout("standard_15q_abcd_v1")
    routes = routes_by_student["stu_01"]
    other_route = routes_by_student["stu_02"][0]
    pdf_path = tmp_path / "optical.pdf"
    render_registered_answer_sheet_pdf(pdf_path, assignment, ((students[0], routes),))
    base = _render_pdf_pages_to_bgr(pdf_path)[0]
    responses = _mixed_responses(10)
    marked = _mark_sheet_answers(
        base, layout, question_start=1, question_end=10, responses=responses
    )
    expected = _expected_score(assignment["answer_key"], responses)

    # Block EVERY ZXing reference across dispatch, scoring, recovery, and fallback.
    _block_all_zxing(monkeypatch)

    # 1. Clean dual-QR sheet (OpenCV-only)
    clean_png = tmp_path / "clean_cv_only.png"
    assert cv2.imwrite(str(clean_png), marked)
    op_clean = execute_routed_scoring_operation(clean_png, workspace_root=tmp_path)
    assert op_clean.batch is not None
    assert len(op_clean.batch.assembly_result.completed_attempts) == 1
    assert op_clean.batch.assembly_result.completed_attempts[0].observations[0].page_result.score == expected

    # 2. Historical single-QR (L-level) sheet (OpenCV-only)
    historical = _obliterate_qr_region(marked, layout, secondary=True, fill=255)
    historical = _paint_qr_onto_region(
        historical,
        layout,
        routes[0].payload_text,
        secondary=False,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
    )
    hist_png = tmp_path / "historical_cv_only.png"
    assert cv2.imwrite(str(hist_png), historical)
    op_hist = execute_routed_scoring_operation(hist_png, workspace_root=tmp_path)
    assert op_hist.batch is not None
    assert len(op_hist.batch.assembly_result.completed_attempts) == 1
    assert op_hist.batch.assembly_result.completed_attempts[0].observations[0].page_result.score == expected

    # 3. Upside-down 180-degree sheet (OpenCV-only)
    rot_png = tmp_path / "rot180_cv_only.png"
    assert cv2.imwrite(str(rot_png), cv2.rotate(marked, cv2.ROTATE_180))
    op_rot = execute_routed_scoring_operation(rot_png, workspace_root=tmp_path)
    assert op_rot.batch is not None
    assert len(op_rot.batch.assembly_result.completed_attempts) == 1
    assert op_rot.batch.assembly_result.completed_attempts[0].observations[0].page_result.score == expected

    # 4. Moderate clockwise skew (+4 degrees) (OpenCV-only)
    h, w = marked.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -4.0, 1.0)
    skewed = cv2.warpAffine(
        marked, mat, (w, h), borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255)
    )
    skew_png = tmp_path / "skewed.png"
    assert cv2.imwrite(str(skew_png), skewed)
    op_skew = execute_routed_scoring_operation(skew_png, workspace_root=tmp_path)
    assert op_skew.batch is not None
    assert len(op_skew.batch.assembly_result.completed_attempts) == 1
    assert op_skew.batch.assembly_result.completed_attempts[0].observations[0].page_result.score == expected

    # 5. Localized shadow gradient across the primary QR region + JPEG compression (OpenCV-only)
    shadowed = marked.astype(np.float32)
    sx = w / float(layout.img_width)
    sy = h / float(layout.img_height)
    qx1 = int(round((layout.qr_x - 10) * sx))
    qy1 = int(round((layout.qr_y - 10) * sy))
    qx2 = int(round((layout.qr_x + layout.qr_size + 10) * sx))
    qy2 = int(round((layout.qr_y + layout.qr_size + 10) * sy))
    shadow_grad = np.linspace(1.0, 0.48, qx2 - qx1, dtype=np.float32)[None, :, None]
    shadowed[qy1:qy2, qx1:qx2] *= shadow_grad
    shadowed = np.clip(shadowed, 0, 255).astype(np.uint8)
    shadow_jpg = tmp_path / "shadowed.jpg"
    assert cv2.imwrite(str(shadow_jpg), shadowed, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    op_shadow = execute_routed_scoring_operation(shadow_jpg, workspace_root=tmp_path)
    assert op_shadow.batch is not None
    assert len(op_shadow.batch.assembly_result.completed_attempts) == 1
    assert op_shadow.batch.assembly_result.completed_attempts[0].observations[0].page_result.score == expected

    # 6. Destroyed primary QR with readable secondary QR (OpenCV-only)
    no_pri_png = tmp_path / "no_pri_cv_only.png"
    assert cv2.imwrite(
        str(no_pri_png), _obliterate_qr_region(marked, layout, secondary=False, fill=0)
    )
    op_no_pri = execute_routed_scoring_operation(no_pri_png, workspace_root=tmp_path)
    assert op_no_pri.batch is not None
    assert len(op_no_pri.batch.assembly_result.completed_attempts) == 1
    assert op_no_pri.batch.assembly_result.completed_attempts[0].observations[0].page_result.score == expected

    # 7. Conflicting redundant QR identities fail closed (OpenCV-only)
    conflict_img = _paint_qr_onto_region(marked, layout, other_route.payload_text, secondary=True)
    conflict_png = tmp_path / "conflict_cv_only.png"
    assert cv2.imwrite(str(conflict_png), conflict_img)
    op_conflict = execute_routed_scoring_operation(conflict_png, workspace_root=tmp_path)
    assert op_conflict.batch is not None
    assert op_conflict.batch.assembly_result.completed_attempts == ()
    assert op_conflict.review is not None and len(op_conflict.review.persisted) == 1
    assert op_conflict.review.persisted[0].metadata.failure_category == "payload_unreadable"

    # 8. Completely unreadable identities enter review safely (OpenCV-only)
    unreadable_img = _obliterate_qr_region(
        _obliterate_qr_region(marked, layout, secondary=False, fill=255),
        layout,
        secondary=True,
        fill=255,
    )
    unreadable_png = tmp_path / "unreadable_cv_only.png"
    assert cv2.imwrite(str(unreadable_png), unreadable_img)
    op_unreadable = execute_routed_scoring_operation(unreadable_png, workspace_root=tmp_path)
    assert op_unreadable.batch is not None
    assert op_unreadable.batch.assembly_result.completed_attempts == ()
    assert op_unreadable.review is not None and len(op_unreadable.review.persisted) == 1
    assert op_unreadable.review.persisted[0].metadata.failure_category == "payload_missing"


@pytest.mark.parametrize(
    ("layout_id", "question_count"),
    (
        ("standard_15q_abcd_v1", 20),
        ("compact_25q_abcd_v1", 30),
    ),
)
def test_multipage_end_to_end_rotated_reversed_and_missing_page_review(
    tmp_path: Path,
    layout_id: str,
    question_count: int,
) -> None:
    """Multi-page integration: reversed order + rotated page 2 + real persisted review items."""
    assignment, students, routes_by_student = _setup_workspace_assignment(
        tmp_path,
        layout_id=layout_id,
        question_count=question_count,
    )
    layout = get_layout(layout_id)
    routes = routes_by_student["stu_01"]
    assert len(routes) == 2

    pdf_path = tmp_path / f"mp_{layout_id}.pdf"
    render_registered_answer_sheet_pdf(pdf_path, assignment, ((students[0], routes),))
    rendered_pages = _render_pdf_pages_to_bgr(pdf_path)
    assert len(rendered_pages) == 2

    responses = _mixed_responses(question_count)
    expected = _expected_score(assignment["answer_key"], responses)
    p1 = _mark_sheet_answers(
        rendered_pages[0],
        layout,
        question_start=routes[0].page.question_start,
        question_end=routes[0].page.question_end,
        responses=responses,
    )
    p2 = _mark_sheet_answers(
        rendered_pages[1],
        layout,
        question_start=routes[1].page.question_start,
        question_end=routes[1].page.question_end,
        responses=responses,
    )

    # Reversed PDF order (page 2 first, rotated 180) + page 1 with destroyed primary QR
    p1_sec_only = _obliterate_qr_region(p1, layout, secondary=False, fill=0)
    p2_rot180 = cv2.rotate(p2, cv2.ROTATE_180)
    combo_pdf = _save_bgr_pages_as_pdf(
        [p2_rot180, p1_sec_only], tmp_path / f"combo_{layout_id}.pdf"
    )
    op = execute_routed_scoring_operation(combo_pdf, workspace_root=tmp_path)
    assert op.batch is not None
    assert len(op.batch.assembly_result.completed_attempts) == 1
    attempt = op.batch.assembly_result.completed_attempts[0]
    assert attempt.routed_result.score == expected
    assert attempt.routed_result.total_points == question_count

    # Now destroy BOTH QRs on page 1 while keeping page 2 valid -> verify real persisted review items
    p1_unreadable = _obliterate_qr_region(
        _obliterate_qr_region(p1, layout, secondary=False, fill=255),
        layout,
        secondary=True,
        fill=255,
    )
    broken_pdf = _save_bgr_pages_as_pdf(
        [p1_unreadable, p2], tmp_path / f"broken_{layout_id}.pdf"
    )
    op_broken = execute_routed_scoring_operation(broken_pdf, workspace_root=tmp_path)
    assert op_broken.batch is not None
    assert op_broken.batch.assembly_result.completed_attempts == ()
    assert op_broken.review is not None and len(op_broken.review.persisted) == 2

    discovered = discover_scan_review_items(tmp_path)
    categories = {item.failure_category for item in discovered.items}
    assert {"payload_missing", "page_conflict"}.issubset(categories)

    missing_item = next(
        item for item in discovered.items if item.failure_category == "payload_missing"
    )
    conflict_item = next(
        item for item in discovered.items if item.failure_category == "page_conflict"
    )
    assert menu_review._format_review_item_pages(missing_item) == ", PDF page 1"
    assert (
        menu_review._format_review_item_pages(conflict_item)
        == ", PDF page 2 (missing answer-sheet page 1)"
    )
    adj_hints = menu_review._adjacency_recovery_hints(missing_item, discovered.items)
    assert len(adj_hints) == 1
    assert "Neighboring PDF page 2" in adj_hints[0]
    assert "missing answer-sheet page 1" in adj_hints[0]


def test_sha256_duplicate_scan_preflight_all_scenarios(tmp_path: Path) -> None:
    """Verify SHA-256 duplicate detection across retained sources, renamed copies, and batches."""
    pdf_a = tmp_path / "batch_a.pdf"
    pdf_a.write_bytes(b"%PDF-1.4\n%identical-content-1\n")
    pdf_a_renamed = tmp_path / "renamed_copy.pdf"
    pdf_a_renamed.write_bytes(pdf_a.read_bytes())
    pdf_b = tmp_path / "batch_b.pdf"
    pdf_b.write_bytes(b"%PDF-1.4\n%different-content-2\n")

    # Fresh workspace: no duplicate
    first = check_duplicate_scan_content(pdf_a, workspace_root=tmp_path)
    assert not first.is_duplicate

    # Intra-batch duplicate detection (same bytes, renamed file)
    batch_results = check_duplicate_scan_batch(
        (pdf_a, pdf_b, pdf_a_renamed), workspace_root=tmp_path
    )
    assert not batch_results[0].is_duplicate
    assert not batch_results[1].is_duplicate
    assert batch_results[2].is_duplicate
    assert batch_results[2].matches[0].matched_kind == "batch_duplicate"

    # Retain pdf_a in workspace -> identical filename AND renamed copy both trigger warning
    retain_source_scan(tmp_path, pdf_a)
    dup_same_name = check_duplicate_scan_content(pdf_a, workspace_root=tmp_path)
    assert dup_same_name.is_duplicate
    assert "matching SHA-256" in format_duplicate_scan_warning(dup_same_name)

    dup_renamed = check_duplicate_scan_content(pdf_a_renamed, workspace_root=tmp_path)
    assert dup_renamed.is_duplicate

    # Different bytes with same filename -> NO content-duplicate warning
    pdf_a.write_bytes(b"%PDF-1.4\n%completely-new-content\n")
    different_same_name = check_duplicate_scan_content(pdf_a, workspace_root=tmp_path)
    assert not different_same_name.is_duplicate


def test_guided_workflow_warns_and_allows_cancel_on_duplicate_scan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    scan_file = tmp_path / "dup.pdf"
    scan_file.write_bytes(b"%PDF-1.4\n%duplicate-bytes\n")
    retain_source_scan(tmp_path, scan_file)

    monkeypatch.setattr(
        menu_scoring.workspace, "get_scoreform_workspace_root", lambda: tmp_path
    )
    monkeypatch.setattr(menu_scoring, "clear_screen", lambda: None)
    monkeypatch.setattr(menu_scoring, "pause_for_user", lambda: None)
    launched = []
    monkeypatch.setattr(
        menu_scoring,
        "launch_guided_scan_to_results",
        lambda *_a, **_k: (launched.append(True) or 0),
    )

    # Cancelling avoids retaining/scoring a duplicate file.
    monkeypatch.setattr("builtins.input", lambda _prompt="": "n")
    rc_cancel = menu_scoring.run_menu_qr_aware_routed_scoring(
        scan_file,
        context_session=AssignmentContextSession(),
    )
    assert rc_cancel == 0
    assert launched == []
    output = capsys.readouterr().out
    assert "identical file contents" in output
    assert "Scan processing cancelled" in output

    # Confirming allows intentional reprocessing.
    monkeypatch.setattr("builtins.input", lambda _prompt="": "y")
    rc_proceed = menu_scoring.run_menu_qr_aware_routed_scoring(
        scan_file,
        context_session=AssignmentContextSession(),
    )
    assert rc_proceed == 0
    assert launched == [True]


def test_parity_groups_by_scan_id_and_adjacency_ignores_resolved_items() -> None:
    # Two independent scans both named "scan.pdf" with 2 odd failures each must NOT merge into 4.
    items = [
        SimpleNamespace(
            status="unresolved",
            failure_category="payload_missing",
            source_filename="scan.pdf",
            source_scan_id="scan_first",
            source_page_number=1,
        ),
        SimpleNamespace(
            status="unresolved",
            failure_category="payload_missing",
            source_filename="scan.pdf",
            source_scan_id="scan_first",
            source_page_number=3,
        ),
        SimpleNamespace(
            status="unresolved",
            failure_category="payload_missing",
            source_filename="scan.pdf",
            source_scan_id="scan_second",
            source_page_number=5,
        ),
        SimpleNamespace(
            status="unresolved",
            failure_category="payload_missing",
            source_filename="scan.pdf",
            source_scan_id="scan_second",
            source_page_number=7,
        ),
    ]
    assert menu_review._detect_parity_hints(items) == ()

    # Resolved missing_pages conflict must not generate a stale adjacency hint.
    resolved_conflict = SimpleNamespace(
        status="resolved",
        failure_category="page_conflict",
        scoreform_failure_category="missing_pages",
        source_filename="scan.pdf",
        source_scan_id="scan_first",
        source_page_number=None,
        details=SimpleNamespace(
            context={"source_page_numbers": [2], "missing_logical_pages": [1]}
        ),
    )
    assert menu_review._adjacency_recovery_hints(items[0], (items[0], resolved_conflict)) == ()
