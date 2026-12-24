"""Focused tests for Issue #233 scan QR fallbacks and review UI clarity."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import cv2
import numpy as np
import pytest
import qrcode
from pds_core.scan_retention import RetainedSourceScan
from PIL import Image

import scoreform.menu_scan_review as menu_review
import scoreform.pds2_scan_dispatch as scan_dispatch
from scoreform.layouts import get_layout, supported_layout_ids
from scoreform.module_errors import (
    ScoreFormQrUnreadableError,
    ScoreFormRetainedPageError,
)
from scoreform.qr_zxing_fallback import QrZxingDecodeResult
from scoreform.qr_zxing_recovery import QrZxingRecoveryResult
from scoreform.retained_page import load_retained_source_page
from scoreform.scoring import _tight_qr_crop_attempts, warp_image_for_qr_fallback
from scoreform.templates import _validate_secondary_qr_geometry


def _retained(tmp_path: Path, suffix: str = ".pdf") -> RetainedSourceScan:
    intake_date = date(2026, 12, 23)
    relative = f"scans/source/{intake_date.isoformat()}/retained{suffix}"
    path = tmp_path / Path(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".png":
        assert cv2.imwrite(str(path), np.full((20, 30, 3), 255, np.uint8))
    else:
        path.write_bytes(b"%PDF-1.4\n%fake\n")
    return RetainedSourceScan(
        source_scan_id="scan_issue233",
        source_filename=f"quiz{suffix}",
        source_sha256="b" * 64,
        retained_source_path=path,
        retained_source_relative_path=relative,
        intake_timestamp=datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc),
        intake_date=intake_date,
    )


def _synthetic_sheet_with_qr(payload: str) -> np.ndarray:
    """Create a synthetic canonical template sheet with 4 registration marks and a QR."""
    layout = get_layout()
    img = np.full((layout.img_height, layout.img_width, 3), 255, dtype=np.uint8)
    for x, y in layout.registration_marks:
        cv2.rectangle(
            img,
            (x, y),
            (x + layout.registration_size, y + layout.registration_size),
            (0, 0, 0),
            -1,
        )
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    qr_pil = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_arr = cv2.resize(
        np.array(qr_pil, dtype=np.uint8),
        (layout.qr_size, layout.qr_size),
        interpolation=cv2.INTER_NEAREST,
    )
    img[
        layout.qr_y : layout.qr_y + layout.qr_size,
        layout.qr_x : layout.qr_x + layout.qr_size,
    ] = cv2.cvtColor(qr_arr, cv2.COLOR_RGB2BGR)
    return img


def test_load_retained_pdf_passes_explicit_dpi(tmp_path, monkeypatch) -> None:
    retained = _retained(tmp_path, ".pdf")
    calls = []

    def convert(path, **kwargs):
        calls.append((path, kwargs))
        return [Image.fromarray(np.full((8, 10, 3), 255, np.uint8), "RGB")]

    monkeypatch.setattr("pdf2image.convert_from_path", convert)
    page = load_retained_source_page(
        retained, 3, workspace_root=tmp_path, dpi=300
    )
    assert page.image.shape == (8, 10, 3)
    assert calls == [
        (
            retained.retained_source_path,
            {"first_page": 3, "last_page": 3, "dpi": 300},
        )
    ]


@pytest.mark.parametrize("bad_dpi", (True, 0, -100, 71, 601, "300"))
def test_load_retained_pdf_rejects_invalid_dpi(tmp_path, bad_dpi) -> None:
    retained = _retained(tmp_path, ".pdf")
    with pytest.raises(ScoreFormRetainedPageError, match="dpi"):
        load_retained_source_page(
            retained, 1, workspace_root=tmp_path, dpi=bad_dpi
        )


def test_tight_qr_crop_attempts_include_adaptive_threshold() -> None:
    crop = np.full((60, 60, 3), 255, dtype=np.uint8)
    labels = [label for label, _ in _tight_qr_crop_attempts(crop)]
    assert "adaptive shadow threshold" in labels


def test_upside_down_sheet_recovers_via_warped_qr_fallback(
    tmp_path, monkeypatch
) -> None:
    payload = "PDS2|scoreform|cls1|wk1|rt_0123456789abcdef0123456789abcdef"
    upright = _synthetic_sheet_with_qr(payload)
    upside_down = cv2.rotate(upright, cv2.ROTATE_180)
    retained = _retained(tmp_path, ".png")

    warped = warp_image_for_qr_fallback(upside_down)
    assert warped is not None

    # Force standard OpenCV and ZXing first passes to miss so the warped/180
    # fallback path is exercised deterministically.
    monkeypatch.setattr(scan_dispatch, "_qr_candidate_images", lambda _img: iter(()))
    monkeypatch.setattr(
        scan_dispatch,
        "recover_qr_with_zxing",
        lambda _img: QrZxingRecoveryResult("no_qr"),
    )

    result = scan_dispatch.detect_qr_payload_text(
        upside_down,
        retained_source=retained,
        source_page_number=1,
        workspace_root=tmp_path,
    )
    assert result.raw_payload_text == payload
    assert result.decode_method is not None
    assert "warped-180" in result.decode_method


def test_pdf_higher_dpi_retry_recovers_failed_page(tmp_path, monkeypatch) -> None:
    payload = "PDS2|scoreform|cls1|wk1|rt_abcdef0123456789abcdef0123456789"
    retained = _retained(tmp_path, ".pdf")
    blank = np.full((40, 40, 3), 255, dtype=np.uint8)
    requested_dpis: list[int | None] = []

    def fake_load(src, page_num, *, workspace_root, dpi=None):
        requested_dpis.append(dpi)
        assert src == retained
        assert page_num == 5
        assert workspace_root == tmp_path
        return np.full((60, 60, 3), (dpi or 200) // 2, dtype=np.uint8)

    def fake_detect(img, **_kwargs):
        # Fail at 200 DPI (value 255) and 300 DPI (value 150), succeed at 400 DPI (value 200).
        if int(img[0, 0, 0]) == 200:
            return "decoded", payload, "zxing-cpp:tight", None
        return "no_qr", None, None, None

    monkeypatch.setattr(scan_dispatch, "load_retained_page_for_qr", fake_load)
    monkeypatch.setattr(scan_dispatch, "_detect_qr_payload_on_image", fake_detect)

    result = scan_dispatch.detect_qr_payload_text(
        blank,
        retained_source=retained,
        source_page_number=5,
        workspace_root=tmp_path,
    )
    assert requested_dpis == [300, 400]
    assert result.raw_payload_text == payload
    assert result.decode_method == "zxing-cpp:tight@400dpi"


def test_pdf_higher_dpi_retry_fails_closed_on_ambiguity(tmp_path, monkeypatch) -> None:
    retained = _retained(tmp_path, ".pdf")
    blank = np.full((40, 40, 3), 255, dtype=np.uint8)

    monkeypatch.setattr(
        scan_dispatch,
        "load_retained_page_for_qr",
        lambda *_a, **_k: np.full((50, 50, 3), 128, dtype=np.uint8),
    )

    calls = iter(
        [
            ("no_qr", None, None, None),
            ("ambiguous", None, None, None),
        ]
    )
    monkeypatch.setattr(
        scan_dispatch, "_detect_qr_payload_on_image", lambda _img, **_k: next(calls)
    )
    monkeypatch.setattr(
        scan_dispatch,
        "save_qr_failure_diagnostics_with_status",
        lambda *_a, **_k: SimpleNamespace(paths=(), errors=()),
    )

    result = scan_dispatch.detect_qr_payload_text(
        blank,
        retained_source=retained,
        source_page_number=2,
        workspace_root=tmp_path,
    )
    assert result.raw_payload_text is None
    assert isinstance(result.error, ScoreFormQrUnreadableError)


def test_warped_fallback_fails_closed_on_conflicting_payloads(monkeypatch) -> None:
    img = np.full((40, 40, 3), 255, dtype=np.uint8)
    monkeypatch.setattr(
        scan_dispatch,
        "warped_qr_fallback_candidates",
        lambda _img: [("warped qr crop", img)],
    )
    monkeypatch.setattr(
        scan_dispatch,
        "decode_qr_with_zxing",
        lambda _img: QrZxingDecodeResult("decoded", ("PDS2|a", "PDS2|b")),
    )
    status, payload, method = scan_dispatch._detect_qr_with_warped_fallback(img)
    assert (status, payload, method) == ("ambiguous", None, None)


def test_review_item_page_formatting_surfaces_scan_scoped_pages() -> None:
    page_scoped = SimpleNamespace(source_page_number=5, details=None)
    assert menu_review._format_review_item_pages(page_scoped) == ", PDF page 5"

    missing_one = SimpleNamespace(
        source_page_number=None,
        details=SimpleNamespace(
            context=MappingProxyType(
                {"source_page_numbers": [6], "missing_logical_pages": [1]}
            )
        ),
    )
    assert (
        menu_review._format_review_item_pages(missing_one)
        == ", PDF page 6 (missing answer-sheet page 1)"
    )

    duplicate = SimpleNamespace(
        source_page_number=None,
        details=SimpleNamespace(
            context=MappingProxyType({"source_page_numbers": [5, 19]})
        ),
    )
    assert menu_review._format_review_item_pages(duplicate) == ", PDF pages 5, 19"

    no_pages = SimpleNamespace(source_page_number=None, details=None)
    assert menu_review._format_review_item_pages(no_pages) == ""


def test_parity_hints_flag_all_odd_or_all_even_qr_failures() -> None:
    odd_items = [
        SimpleNamespace(
            status="unresolved",
            failure_category="payload_missing",
            source_filename="P8a.pdf",
            source_scan_id="scan_p8a",
            source_page_number=page,
        )
        for page in (5, 11, 19)
    ]
    hints = menu_review._detect_parity_hints(odd_items)
    assert len(hints) == 1
    assert (
        "All 3 currently unresolved QR failures in P8a.pdf occurred on odd-numbered PDF pages (5, 11, 19)"
        in hints[0]
    )

    mixed_items = [
        SimpleNamespace(
            status="unresolved",
            failure_category="payload_missing",
            source_filename="mixed.pdf",
            source_page_number=page,
        )
        for page in (5, 6, 11)
    ]
    assert menu_review._detect_parity_hints(mixed_items) == ()

    too_few = odd_items[:2]
    assert menu_review._detect_parity_hints(too_few) == ()


@pytest.mark.parametrize("layout_id", supported_layout_ids())
def test_secondary_qr_geometry_is_collision_free_and_outside_corner_zones(
    layout_id: str,
) -> None:
    layout = get_layout(layout_id)
    rect = _validate_secondary_qr_geometry(layout)
    assert rect.right > rect.left
    assert rect.top > rect.bottom
    # Secondary QR must remain outside the 22% corner registration search zones.
    corner_x_min = layout.img_width * 0.22
    corner_x_max = layout.img_width * (1.0 - 0.22)
    assert layout.secondary_qr_x >= corner_x_min
    assert layout.secondary_qr_x + layout.secondary_qr_size <= corner_x_max


def test_destroyed_primary_qr_recovers_via_secondary_qr(tmp_path, monkeypatch) -> None:
    payload = "PDS2|scoreform|cls1|wk1|rt_0123456789abcdef0123456789abcdef"
    layout = get_layout()
    sheet = _synthetic_sheet_with_qr(payload)
    # Paint the redundant secondary QR in its canonical bottom position, then
    # completely obliterate the primary top-right QR.
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    qr_pil = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_arr = cv2.resize(
        np.array(qr_pil, dtype=np.uint8),
        (layout.secondary_qr_size, layout.secondary_qr_size),
        interpolation=cv2.INTER_NEAREST,
    )
    sheet[
        layout.secondary_qr_y : layout.secondary_qr_y + layout.secondary_qr_size,
        layout.secondary_qr_x : layout.secondary_qr_x + layout.secondary_qr_size,
    ] = cv2.cvtColor(qr_arr, cv2.COLOR_RGB2BGR)
    # Destroy primary top-right QR with a solid black blotch.
    sheet[
        layout.qr_y : layout.qr_y + layout.qr_size,
        layout.qr_x : layout.qr_x + layout.qr_size,
    ] = 0

    retained = _retained(tmp_path, ".png")
    monkeypatch.setattr(scan_dispatch, "_qr_candidate_images", lambda _img: iter(()))
    monkeypatch.setattr(
        scan_dispatch,
        "recover_qr_with_zxing",
        lambda _img: QrZxingRecoveryResult("no_qr"),
    )

    result = scan_dispatch.detect_qr_payload_text(
        sheet,
        retained_source=retained,
        source_page_number=1,
        workspace_root=tmp_path,
    )
    assert result.raw_payload_text == payload
    assert result.decode_method is not None
    assert "secondary-qr" in result.decode_method


def test_duplicate_submission_and_adjacency_hints() -> None:
    missing_page_5 = SimpleNamespace(
        status="unresolved",
        failure_category="payload_missing",
        scoreform_failure_category="qr_detection",
        source_filename="P4a.pdf",
        source_scan_id="scan_1",
        source_page_number=5,
        details=None,
    )
    duplicate_page_5 = SimpleNamespace(
        status="unresolved",
        failure_category="payload_missing",
        scoreform_failure_category="qr_detection",
        source_filename="P4a.pdf",
        source_scan_id="scan_2",
        source_page_number=5,
        details=None,
    )
    conflict_page_6 = SimpleNamespace(
        status="unresolved",
        failure_category="page_conflict",
        scoreform_failure_category="missing_pages",
        source_filename="P4a.pdf",
        source_scan_id="scan_1",
        source_page_number=None,
        details=SimpleNamespace(
            context=MappingProxyType(
                {"source_page_numbers": [6], "missing_logical_pages": [1]}
            )
        ),
    )

    all_items = (missing_page_5, duplicate_page_5, conflict_page_6)
    dup_hints = menu_review._detect_duplicate_submission_hints(all_items)
    assert len(dup_hints) == 1
    assert "P4a.pdf" in dup_hints[0]
    assert "5" in dup_hints[0]

    adj_hints = menu_review._adjacency_recovery_hints(missing_page_5, all_items)
    assert len(adj_hints) == 1
    assert "Neighboring PDF page 6" in adj_hints[0]
    assert "missing answer-sheet page 1" in adj_hints[0]

    # Different scan_id must not produce a cross-scan adjacency hint.
    assert menu_review._adjacency_recovery_hints(duplicate_page_5, all_items) == ()
