"""Generate the 6-page Issue #233 / PR #234 physical qualification package.

Creates an isolated synthetic workspace, a ready-to-print 6-page US Letter PDF
(comparing historical L-level single-QR and proposed M-level dual-QR layouts,
plus a 2-page assignment for upside-down testing), a marking guide, an expected
results manifest, and designated scan_inbox/ and reports/ directories.

Never touches any operational school workspace.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import qrcode
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas as rl_canvas

from scoreform.answer_sheet_persistence import (
    transition_answer_sheet_issuance,
    write_answer_sheet_record_set,
)
from scoreform.answer_sheet_records import build_answer_sheet_record_set
from scoreform.answer_sheet_routes import (
    build_answer_sheet_route_set,
    persist_answer_sheet_route_set,
)
from scoreform.layouts import get_layout
from scoreform.templates import (
    _draw_qr_vector,
    _pdf_coord,
    _pdf_rect,
    _validate_render_context,
    draw_student_answer_sheet_page,
    plan_answer_sheet_header,
)
from scoreform.work_paths import scoreform_work_paths

QUALIFICATION_MARKER = "ISSUE233_SYNTHETIC_QUALIFICATION_WORKSPACE"


def _draw_historical_single_l_qr_page(
    c,
    assignment_data: dict[str, Any],
    student_data: dict[str, Any],
    route,
    layout,
) -> None:
    """Faithfully render the pre-PR #234 single-QR ERROR_CORRECT_L sheet."""
    page = _validate_render_context(assignment_data, student_data, route, layout)
    for x, y in layout.registration_marks:
        _pdf_rect(
            c,
            x,
            y,
            layout.registration_size,
            layout.registration_size,
            fill=True,
            layout=layout,
        )

    header = plan_answer_sheet_header(
        assignment_title=str(assignment_data.get("title", "")),
        student_name=(
            f"{student_data.get('last_name', '')}, "
            f"{student_data.get('first_name', '')}"
        ),
        student_id=str(student_data.get("student_id", "")),
        class_id=str(student_data.get("class_id", "")),
        period=str(student_data.get("period", "")),
        logical_page=page.logical_page,
        total_pages=page.total_pages,
        question_start=page.question_start,
        question_end=page.question_end,
        page_id=page.page_id,
        route_id=route.locator.route_id,
        layout=layout,
    )
    for run in header.text_runs:
        c.setFont(run.font_name, run.font_size)
        c.drawString(run.x, run.baseline_y, run.text)

    c.setLineWidth(1)
    c.setFont("Helvetica", 12)
    for slot, question_number in zip(
        layout.question_slots, range(page.question_start, page.question_end + 1)
    ):
        q_x, q_y = _pdf_coord(slot.label_x, slot.label_y, layout)
        c.drawString(q_x, q_y, f"{question_number}.")
        for box in slot.boxes:
            _pdf_rect(c, box.x, box.y, box.size, box.size, fill=False, layout=layout)
            c.setFont("Helvetica", layout.choice_font_size)
            letter_x, letter_y = _pdf_coord(
                box.x + box.size + layout.choice_label_offset, slot.label_y, layout
            )
            c.drawString(letter_x, letter_y, box.choice)
            c.setFont("Helvetica", layout.question_font_size)

    # Render single primary vector QR using historical ERROR_CORRECT_L (no secondary QR).
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr.add_data(route.payload_text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    pd_x, pd_top = _pdf_coord(layout.qr_x, layout.qr_y, layout)
    pd_size = layout.qr_size * layout.pdf_scale
    pitch = pd_size / len(matrix)
    bottom = pd_top - pd_size
    c.saveState()
    try:
        c.setFillColorRGB(1, 1, 1)
        c.rect(pd_x, bottom, pd_size, pd_size, stroke=0, fill=1)
        c.setFillColorRGB(0, 0, 0)
        dark_modules = c.beginPath()
        for row_index, row in enumerate(matrix):
            module_bottom = bottom + (len(matrix) - row_index - 1) * pitch
            run_start = None
            for col_index, dark in enumerate((*row, False)):
                if dark and run_start is None:
                    run_start = col_index
                elif not dark and run_start is not None:
                    dark_modules.rect(
                        pd_x + run_start * pitch,
                        module_bottom,
                        (col_index - run_start) * pitch,
                        pitch,
                    )
                    run_start = None
        c.drawPath(dark_modules, stroke=0, fill=1)
    finally:
        c.restoreState()


def _create_assignment_and_routes(
    workspace_root: Path,
    *,
    class_id: str,
    assignment_id: str,
    title: str,
    layout_id: str,
    question_count: int,
    student_id: str,
    student_last: str,
    student_first: str,
    seed_hex: int,
) -> tuple[dict[str, Any], dict[str, Any], tuple[Any, ...]]:
    paths = scoreform_work_paths(workspace_root, class_id, assignment_id)
    paths.assignment_path.parent.mkdir(parents=True, exist_ok=True)
    choices = ["A", "B", "C", "D"]
    answer_key = {str(q): choices[(q - 1) % 4] for q in range(1, question_count + 1)}
    assignment = {
        "assignment_id": assignment_id,
        "title": title,
        "question_count": question_count,
        "choices": choices,
        "layout_id": layout_id,
        "answer_key": answer_key,
        "standards": {str(q): [] for q in range(1, question_count + 1)},
    }
    paths.assignment_path.write_text(
        json.dumps(assignment, indent=2), encoding="utf-8"
    )

    paths.roster_path.parent.mkdir(parents=True, exist_ok=True)
    existing_lines = (
        paths.roster_path.read_text(encoding="utf-8").splitlines()
        if paths.roster_path.exists()
        else ["class_id,student_id,last_name,first_name,period"]
    )
    row = f"{class_id},{student_id},{student_last},{student_first},1"
    if row not in existing_lines:
        existing_lines.append(row)
    paths.roster_path.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")

    student = {
        "class_id": class_id,
        "student_id": student_id,
        "last_name": student_last,
        "first_name": student_first,
        "period": "1",
    }
    records = build_answer_sheet_record_set(
        class_id,
        assignment,
        student,
        generation_id=f"gen_{seed_hex:032x}",
        artifact_id=f"art_{seed_hex:032x}",
        output_kind="individual_pdf",
        reason="initial",
    )
    write_answer_sheet_record_set(workspace_root, paths.work_ref, records)
    route_set = build_answer_sheet_route_set(paths.work_ref, records)
    persisted = persist_answer_sheet_route_set(
        workspace_root, paths.work_ref, records, route_set
    )
    transition_answer_sheet_issuance(
        workspace_root,
        paths.work_ref,
        records.issuance.issuance_id,
        expected_revision=1,
        new_status="issued",
        timestamp=records.issuance.lifecycle.updated_at,
    )
    return assignment, student, persisted.routes


def _mixed_pattern(start: int, end: int) -> dict[int, str]:
    pattern = ("A", "C", "B", "D", "BLANK", "AMBIGUOUS", "B", "A")
    return {q: pattern[(q - 1) % len(pattern)] for q in range(start, end + 1)}


def _score_of(answer_key: dict[str, str], responses: dict[int, str]) -> int:
    return sum(1 for q, resp in responses.items() if resp == answer_key[str(q)])


def _is_recognized_qualification_package(output_dir: Path) -> bool:
    """Return True only when output_dir is a verified Issue #233 synthetic package."""
    manifest_path = output_dir / "expected_manifest.json"
    marker_path = output_dir / "workspace" / f"{QUALIFICATION_MARKER}.txt"
    if (
        output_dir.is_symlink()
        or not output_dir.is_dir()
        or manifest_path.is_symlink()
        or not manifest_path.is_file()
        or marker_path.is_symlink()
        or not marker_path.is_file()
    ):
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(manifest, dict) and manifest.get("marker") == QUALIFICATION_MARKER


def generate_package(output_dir: Path, *, overwrite: bool = False) -> Path:
    if output_dir.exists() and any(output_dir.iterdir()):
        if not overwrite:
            raise FileExistsError(
                f"Output directory {output_dir} is not empty. Pass --overwrite only to "
                "regenerate an existing recognized Issue #233 qualification package."
            )
        if not _is_recognized_qualification_package(output_dir):
            raise ValueError(
                f"Refusing to overwrite {output_dir}: directory is not a recognized "
                "Issue #233 synthetic qualification package."
            )
        # Regenerate only generated package assets; preserve scan_inbox/ and reports/.
        for subdir in ("workspace", "printable"):
            target = output_dir / subdir
            if target.exists() and not target.is_symlink():
                shutil.rmtree(target)
        for filename in ("expected_manifest.json", "MARKING_GUIDE.md", "README.md"):
            target = output_dir / filename
            if target.exists() and not target.is_symlink():
                target.unlink()

    ws_dir = output_dir / "workspace"
    printable_dir = output_dir / "printable"
    scan_inbox_dir = output_dir / "scan_inbox"
    reports_dir = output_dir / "reports"
    for d in (ws_dir, printable_dir, scan_inbox_dir, reports_dir):
        d.mkdir(parents=True, exist_ok=True)

    (ws_dir / f"{QUALIFICATION_MARKER}.txt").write_text(
        "Isolated synthetic workspace for ScoreForm Issue #233 / PR #234 physical qualification.\n",
        encoding="utf-8",
    )

    class_id = "qual_233"
    # Distinct synthetic assignments/students for all 6 pages (no duplicate-attempt collisions).
    a_std_hist, s_std_hist, r_std_hist = _create_assignment_and_routes(
        ws_dir,
        class_id=class_id,
        assignment_id="std15_hist_l",
        title="Qual P1 Std15 Historical L",
        layout_id="standard_15q_abcd_v1",
        question_count=15,
        student_id="qual_stu_1",
        student_last="Qual",
        student_first="StdHist",
        seed_hex=1,
    )
    a_std_prop, s_std_prop, r_std_prop = _create_assignment_and_routes(
        ws_dir,
        class_id=class_id,
        assignment_id="std15_prop_m",
        title="Qual P2 Std15 Proposed M Dual",
        layout_id="standard_15q_abcd_v1",
        question_count=15,
        student_id="qual_stu_2",
        student_last="Qual",
        student_first="StdProp",
        seed_hex=2,
    )
    a_cmp_hist, s_cmp_hist, r_cmp_hist = _create_assignment_and_routes(
        ws_dir,
        class_id=class_id,
        assignment_id="cmp25_hist_l",
        title="Qual P3 Cmp25 Historical L",
        layout_id="compact_25q_abcd_v1",
        question_count=25,
        student_id="qual_stu_3",
        student_last="Qual",
        student_first="CmpHist",
        seed_hex=3,
    )
    a_cmp_prop, s_cmp_prop, r_cmp_prop = _create_assignment_and_routes(
        ws_dir,
        class_id=class_id,
        assignment_id="cmp25_prop_m",
        title="Qual P4 Cmp25 Proposed M Dual",
        layout_id="compact_25q_abcd_v1",
        question_count=25,
        student_id="qual_stu_4",
        student_last="Qual",
        student_first="CmpProp",
        seed_hex=4,
    )
    a_mp20, s_mp20, r_mp20 = _create_assignment_and_routes(
        ws_dir,
        class_id=class_id,
        assignment_id="std20_mp_prop_m",
        title="Qual P5-P6 Std20 MultiPage M Dual",
        layout_id="standard_15q_abcd_v1",
        question_count=20,
        student_id="qual_stu_5",
        student_last="Qual",
        student_first="MultiPage",
        seed_hex=5,
    )

    pdf_path = printable_dir / "issue233_physical_qualification_6pages.pdf"
    c = rl_canvas.Canvas(str(pdf_path), pagesize=letter)
    c.setFillColorRGB(0, 0, 0)
    c.setStrokeColorRGB(0, 0, 0)

    # Page 1: Standard 15q, historical L-level single QR
    _draw_historical_single_l_qr_page(
        c, a_std_hist, s_std_hist, r_std_hist[0], get_layout("standard_15q_abcd_v1")
    )
    c.showPage()
    # Page 2: Standard 15q, proposed M-level dual QR
    draw_student_answer_sheet_page(
        c, a_std_prop, s_std_prop, r_std_prop[0], get_layout("standard_15q_abcd_v1")
    )
    c.showPage()
    # Page 3: Compact 25q, historical L-level single QR
    _draw_historical_single_l_qr_page(
        c, a_cmp_hist, s_cmp_hist, r_cmp_hist[0], get_layout("compact_25q_abcd_v1")
    )
    c.showPage()
    # Page 4: Compact 25q, proposed M-level dual QR
    draw_student_answer_sheet_page(
        c, a_cmp_prop, s_cmp_prop, r_cmp_prop[0], get_layout("compact_25q_abcd_v1")
    )
    c.showPage()
    # Page 5: Standard 20q, logical page 1 of 2, proposed M-level dual QR
    draw_student_answer_sheet_page(
        c, a_mp20, s_mp20, r_mp20[0], get_layout("standard_15q_abcd_v1")
    )
    c.showPage()
    # Page 6: Standard 20q, logical page 2 of 2, proposed M-level dual QR (scan upside down!)
    draw_student_answer_sheet_page(
        c, a_mp20, s_mp20, r_mp20[1], get_layout("standard_15q_abcd_v1")
    )
    c.showPage()
    c.save()

    pages_spec = [
        (1, "std15_hist_l", "qual_stu_1", r_std_hist[0], a_std_hist, "historical_L_single_qr", "upright"),
        (2, "std15_prop_m", "qual_stu_2", r_std_prop[0], a_std_prop, "proposed_M_dual_qr", "upright"),
        (3, "cmp25_hist_l", "qual_stu_3", r_cmp_hist[0], a_cmp_hist, "historical_L_single_qr", "upright"),
        (4, "cmp25_prop_m", "qual_stu_4", r_cmp_prop[0], a_cmp_prop, "proposed_M_dual_qr", "upright"),
        (5, "std20_mp_prop_m", "qual_stu_5", r_mp20[0], a_mp20, "proposed_M_dual_qr", "upright"),
        (6, "std20_mp_prop_m", "qual_stu_5", r_mp20[1], a_mp20, "proposed_M_dual_qr", "upside_down_180"),
    ]

    manifest_pages = []
    guide_lines = [
        "# Issue #233 / PR #234 — Marking Guide (6 Physical Pages)",
        "",
        "Print `printable/issue233_physical_qualification_6pages.pdf` at **100% / Actual Size** on US Letter paper.",
        "Fill boxes darkly with pencil or black pen. For `AMBIGUOUS`, fill **both A and B**. For `BLANK`, leave all boxes empty.",
        "",
    ]
    for phys_page, assignment_id, student_id, route, assignment, qr_mode, feed_dir in pages_spec:
        q_start = route.page.question_start
        q_end = route.page.question_end
        responses = _mixed_pattern(q_start, q_end)
        score = _score_of(assignment["answer_key"], responses)
        total_points = q_end - q_start + 1
        blanks = [q for q, r in responses.items() if r == "BLANK"]
        ambigs = [q for q, r in responses.items() if r == "AMBIGUOUS"]

        manifest_pages.append(
            {
                "physical_page": phys_page,
                "class_id": class_id,
                "assignment_id": assignment_id,
                "student_id": student_id,
                "page_id": route.page.page_id,
                "route_id": route.locator.route_id,
                "logical_page": route.page.logical_page,
                "total_pages": route.page.total_pages,
                "question_start": q_start,
                "question_end": q_end,
                "qr_mode": qr_mode,
                "recommended_feed_orientation": feed_dir,
                "expected_responses": {str(q): r for q, r in responses.items()},
                "expected_score": score,
                "expected_total_points": total_points,
                "expected_blank_questions": blanks,
                "expected_ambiguous_questions": ambigs,
            }
        )

        guide_lines.extend(
            [
                f"## Physical Page {phys_page} — `{assignment_id}` (logical page {route.page.logical_page}/{route.page.total_pages})",
                f"- **QR configuration:** `{qr_mode}`",
                f"- **Scanner feed orientation:** **{feed_dir}**",
                f"- **Expected score:** **{score}/{total_points}** (blank: {blanks}, ambiguous A+B: {ambigs})",
                "- **Answers to mark:**",
                "  " + ", ".join(f"Q{q}:{r}" for q, r in responses.items()),
                "",
            ]
        )

    manifest = {
        "marker": QUALIFICATION_MARKER,
        "class_id": class_id,
        "expected_attempts": {
            "std15_hist_l": {"student_id": "qual_stu_1", "score": _score_of(a_std_hist["answer_key"], _mixed_pattern(1, 15)), "total_points": 15},
            "std15_prop_m": {"student_id": "qual_stu_2", "score": _score_of(a_std_prop["answer_key"], _mixed_pattern(1, 15)), "total_points": 15},
            "cmp25_hist_l": {"student_id": "qual_stu_3", "score": _score_of(a_cmp_hist["answer_key"], _mixed_pattern(1, 25)), "total_points": 25},
            "cmp25_prop_m": {"student_id": "qual_stu_4", "score": _score_of(a_cmp_prop["answer_key"], _mixed_pattern(1, 25)), "total_points": 25},
            "std20_mp_prop_m": {"student_id": "qual_stu_5", "score": _score_of(a_mp20["answer_key"], _mixed_pattern(1, 20)), "total_points": 20},
        },
        "pages": manifest_pages,
    }
    (output_dir / "expected_manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    (output_dir / "MARKING_GUIDE.md").write_text(
        "\n".join(guide_lines), encoding="utf-8"
    )

    readme_lines = [
        "# Issue #233 / PR #234 — Physical Qualification Package",
        "",
        "## Files",
        "- `printable/issue233_physical_qualification_6pages.pdf` — 6-page US Letter printable PDF",
        "- `MARKING_GUIDE.md` — exact answers to mark on every page and expected scores",
        "- `workspace/` — isolated synthetic workspace (never touches your real school workspace)",
        "- `scan_inbox/` — save your single scanned PDF here as `issue233_scan.pdf`",
        "- `reports/` — qualification PASS/FAIL report output directory",
        "",
        "## Steps (Brother monochrome laser + Epson ES-50 portable scanner)",
        "1. Print `printable/issue233_physical_qualification_6pages.pdf` at **100% / Actual Size**.",
        "2. Mark all 6 pages using `MARKING_GUIDE.md`.",
        "3. Scan all 6 pages single-sided into **one PDF** (feed **physical page 6 upside down** to test 180° recovery).",
        "4. Save the PDF as `scan_inbox/issue233_scan.pdf`.",
        "5. Run the qualification runner from the repository root:",
        "",
        "```powershell",
        f'.venv\\Scripts\\python.exe scripts\\run_issue233_physical_qualification.py --package-dir "{output_dir}"',
        "```",
        "",
        "## Cleanup",
        "After reviewing the report, you may safely delete this generated directory:",
        "```powershell",
        f'Remove-Item -Recurse -Force "{output_dir}"',
        "```",
        "",
    ]
    (output_dir / "README.md").write_text("\n".join(readme_lines), encoding="utf-8")
    # Ensure unused helper reference stays clean
    _ = _draw_qr_vector
    return pdf_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("local_outputs/issue233_physical_qualification"),
        help="Target directory for the generated synthetic qualification package.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing package directory.",
    )
    args = parser.parse_args(argv)
    pdf = generate_package(args.output_dir.resolve(), overwrite=args.overwrite)
    print(f"Generated Issue #233 physical qualification package at: {args.output_dir.resolve()}")
    print(f"Printable 6-page PDF: {pdf}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
