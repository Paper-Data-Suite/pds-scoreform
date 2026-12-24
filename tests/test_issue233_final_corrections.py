"""Regression matrix for PR #234 final corrections:
original-resolution vs registration-normalized redundant QR identity verification.
"""

from __future__ import annotations

import numpy as np
import pytest

import scoreform.pds2_scan_dispatch as scan_dispatch

PAYLOAD_A = "PDS2|m=scoreform|c=cls1|w=quiz1|r=rt_" + "a" * 32
PAYLOAD_B = "PDS2|m=scoreform|c=cls1|w=quiz1|r=rt_" + "b" * 32


def _tagged_image(tag: int, shape: tuple[int, int, int] = (1650, 1275, 3)) -> np.ndarray:
    """Create a synthetic image carrying an integer tag in channel 0."""
    img = np.full(shape, 255, dtype=np.uint8)
    img[:, :, 0] = tag
    return img


@pytest.mark.parametrize(
    ("orig_payloads", "warped_payloads", "warp_succeeds", "expected_ok"),
    (
        # Exact independently identified defect: original has A+B, warped has A only!
        ({PAYLOAD_A, PAYLOAD_B}, {PAYLOAD_A}, True, False),
        ({PAYLOAD_A, PAYLOAD_B}, {PAYLOAD_B}, True, False),
        ({PAYLOAD_A, PAYLOAD_B}, set(), True, False),
        ({PAYLOAD_A, PAYLOAD_B}, {PAYLOAD_A}, False, False),
        ({PAYLOAD_A}, {PAYLOAD_A, PAYLOAD_B}, True, False),
        ({PAYLOAD_B}, {PAYLOAD_A, PAYLOAD_B}, True, False),
        ({PAYLOAD_A}, {PAYLOAD_B}, True, False),
        ({PAYLOAD_A, PAYLOAD_B}, {PAYLOAD_A, PAYLOAD_B}, True, False),
        # Agreement / single-survivor / historical cases
        ({PAYLOAD_A}, {PAYLOAD_A}, True, True),
        ({PAYLOAD_A}, set(), True, True),
        ({PAYLOAD_A}, set(), False, True),
        (set(), {PAYLOAD_A}, True, True),
        (set(), set(), True, True),
    ),
)
def test_original_and_warped_qr_agreement_matrix(
    monkeypatch: pytest.MonkeyPatch,
    orig_payloads: set[str],
    warped_payloads: set[str],
    warp_succeeds: bool,
    expected_ok: bool,
) -> None:
    """Verify both original-resolution and registration-warped QR regions are checked."""
    orig_img = _tagged_image(10)
    warped_img = _tagged_image(20) if warp_succeeds else None

    monkeypatch.setattr(
        scan_dispatch, "warp_image_for_qr_fallback", lambda _img: warped_img
    )

    def fake_decode(crop: np.ndarray) -> set[str]:
        tag = int(crop[0, 0, 0])
        if tag == 10:
            return set(orig_payloads)
        if tag == 20:
            return set(warped_payloads)
        return set()

    monkeypatch.setattr(
        scan_dispatch, "_decode_small_qr_region_payloads", fake_decode
    )

    result = scan_dispatch._verify_redundant_qr_agreement(orig_img, PAYLOAD_A)
    assert result is expected_ok


def test_exact_high_dpi_defect_reproduction_rejects_conflicting_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reproduce the exact independent review defect:
    Original 400 DPI image has A (primary) and B (secondary).
    Registration-warped image loses detail on secondary and reads only A.
    Even though registration marks are detected, the scan MUST be rejected as ambiguous.
    """
    orig_400dpi = _tagged_image(100, shape=(4400, 3400, 3))
    warped_norm = _tagged_image(200, shape=(1650, 1275, 3))

    monkeypatch.setattr(
        scan_dispatch, "warp_image_for_qr_fallback", lambda _img: warped_norm
    )
    monkeypatch.setattr(
        scan_dispatch,
        "_expected_qr_crop_candidates",
        lambda _img: [("tight", _tagged_image(101, (300, 300, 3)))],
    )
    monkeypatch.setattr(
        scan_dispatch,
        "_expected_secondary_qr_crop_candidates",
        lambda _img: [("secondary_tight", _tagged_image(102, (300, 300, 3)))],
    )

    def fake_decode(crop: np.ndarray) -> set[str]:
        tag = int(crop[0, 0, 0])
        if tag == 101:
            return {PAYLOAD_A}  # Original primary: A
        if tag == 102:
            return {PAYLOAD_B}  # Original secondary: B (readable at native resolution!)
        if tag == 200:
            return {PAYLOAD_A}  # Warped image lost detail on secondary, sees only A
        return set()

    monkeypatch.setattr(
        scan_dispatch, "_decode_small_qr_region_payloads", fake_decode
    )

    status, payload, method, _err = scan_dispatch._detect_qr_payload_on_image(
        orig_400dpi,
        high_dpi_retry=True,
    )
    assert status == "ambiguous"
    assert payload is None
    assert method is None
