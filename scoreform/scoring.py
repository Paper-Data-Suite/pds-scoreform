import datetime
import os
import re
import secrets
from dataclasses import dataclass, field
from typing import Literal

import cv2
import numpy as np

from scoreform import workspace
from scoreform.config import (
    FULL_PAGE_DIAGNOSTICS_ENV,
    LOCAL_DEBUG_DIR,
    LOCAL_OUTPUTS_DIR,
    MAX_ASSIGNMENT_QUESTION_COUNT,
)
from scoreform.diagnostic_artifacts import (
    DiagnosticArtifactWarning,
    write_png_diagnostic_artifact,
)
from scoreform.layouts import AnswerSheetLayout, get_layout
from scoreform.module_errors import (
    ScoreFormPageScoringError,
    ScoreFormQrDiagnosticWriteError,
)
from scoreform.qr_zxing_fallback import decode_qr_with_zxing

CORNER_ZONE_FRACTION = 0.22
MIN_REGISTRATION_SIZE_RATIO = 0.65
MAX_REGISTRATION_SIZE_RATIO = 4.0
_MAX_UPSCALE_PIXELS = 12_000_000


@dataclass(frozen=True, slots=True)
class PageOrientationDecision:
    """Authoritative physical orientation decision for a registration-warped page."""

    status: Literal["upright", "rotated_180", "uncertain", "contradictory"]
    rotation_degrees: int | None
    source: str
    qr_orientations: tuple[int, ...] = ()
    upright_border_score: float = 0.0
    rotated_border_score: float = 0.0

@dataclass
class ManualScoringFailure:
    page_num: int | None
    reason: str


@dataclass
class ManualScoringSummary:
    pages_processed: int = 0
    pages_scored: int = 0
    failures: list[ManualScoringFailure] = field(default_factory=list)

    @property
    def pages_failed_skipped(self):
        return len(
            [failure for failure in self.failures if failure.page_num is not None]
        )

    def record_processed_page(self):
        self.pages_processed += 1

    def record_scored_page(self):
        self.pages_scored += 1

    def record_failure(self, page_num, reason):
        self.failures.append(ManualScoringFailure(page_num, reason))

    def format(self):
        lines = [
            "",
            "Manual scoring summary:",
            f"- Pages processed: {self.pages_processed}",
            f"- Pages scored: {self.pages_scored}",
            f"- Pages failed/skipped: {self.pages_failed_skipped}",
        ]

        if self.failures:
            lines.extend(["", "Failures:"])
            for failure in self.failures:
                if failure.page_num is None:
                    lines.append(f"- {failure.reason}")
                else:
                    lines.append(f"- Page {failure.page_num}: {failure.reason}")

        if self.pages_scored == 0:
            lines.extend(["", "No pages were scored."])

        if self.pages_failed_skipped:
            lines.extend(
                [
                    "",
                    "WARNING: Some pages were not scored; results may be incomplete.",
                    "Review failed pages before treating results as final.",
                ]
            )
        elif self.failures:
            lines.extend(
                [
                    "",
                    "WARNING: Manual scoring did not complete successfully.",
                    "Review the failure details before retrying.",
                ]
            )

        return "\n".join(lines)


class ManualScoringResults(list):
    def __init__(self, *args, summary=None):
        super().__init__(*args)
        self.summary = summary or ManualScoringSummary()


@dataclass(frozen=True, slots=True)
class QrDiagnosticWriteResult:
    paths: tuple[str, ...] = ()
    errors: tuple[Exception, ...] = ()

    def __post_init__(self):
        if not isinstance(self.paths, tuple) or any(
            not isinstance(path, str) or not path for path in self.paths
        ):
            raise TypeError("paths must contain only nonempty strings.")
        if len(self.paths) != len(set(self.paths)):
            raise ValueError("paths must not contain duplicates.")
        if not isinstance(self.errors, tuple) or any(
            not isinstance(error, Exception) for error in self.errors
        ):
            raise TypeError("errors must contain only Exception values.")


def order_points(pts):
    """Orders points in top-left, top-right, bottom-left, bottom-right order."""
    rect = np.zeros((4, 2), dtype="float32")

    # Top-left point has the smallest sum; bottom-right has the largest sum.
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[3] = pts[np.argmax(s)]

    # Top-right point has the smallest difference; bottom-left has the largest difference.
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[2] = pts[np.argmax(diff)]

    return rect


def _infer_question_count(answer_key, default=10):
    """Infer the question count from a validated answer_key dict if possible."""
    if not isinstance(answer_key, dict) or not answer_key:
        return default

    keys = []
    for key in answer_key.keys():
        if isinstance(key, int):
            keys.append(key)
        elif isinstance(key, str) and key.isdigit():
            keys.append(int(key))
        else:
            return default

    if not keys:
        return default

    max_question = max(keys)
    if max_question > MAX_ASSIGNMENT_QUESTION_COUNT:
        return default

    if set(keys) == set(range(1, max_question + 1)):
        return max_question
    return default


def non_overwriting_path(path):
    """Return path unchanged unless it exists, then append a numeric suffix."""
    path = os.fspath(path)
    if not os.path.exists(path):
        return path

    root, ext = os.path.splitext(path)
    counter = 2
    while True:
        candidate = f"{root}_{counter}{ext}"
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _expected_corner_regions(img_w, img_h):
    """Return expected registration zones as (expected_center, bounds) pairs."""
    zone_w = img_w * CORNER_ZONE_FRACTION
    zone_h = img_h * CORNER_ZONE_FRACTION

    return [
        ((img_w * 0.1, img_h * 0.1), (0, 0, zone_w, zone_h)),
        ((img_w * 0.9, img_h * 0.1), (img_w - zone_w, 0, img_w, zone_h)),
        ((img_w * 0.1, img_h * 0.9), (0, img_h - zone_h, zone_w, img_h)),
        ((img_w * 0.9, img_h * 0.9), (img_w - zone_w, img_h - zone_h, img_w, img_h)),
    ]


def _registration_size_bounds(img_w, img_h, layout=None):
    resolved = get_layout() if layout is None else layout
    scale = min(img_w / resolved.img_width, img_h / resolved.img_height)
    expected_size = resolved.registration_size * scale
    min_size = max(12, expected_size * MIN_REGISTRATION_SIZE_RATIO)
    max_size = expected_size * MAX_REGISTRATION_SIZE_RATIO
    return min_size, max_size, expected_size


def _score_registration_candidate(candidate, expected_center, expected_size):
    cX, cY = candidate["center"]
    ex_x, ex_y = expected_center
    distance = np.sqrt((cX - ex_x) ** 2 + (cY - ex_y) ** 2)
    distance_score = distance / max(expected_size, 1)

    aspect_ratio = candidate["width"] / float(candidate["height"])
    aspect_score = abs(np.log(aspect_ratio))

    size_score = abs(candidate["area"] - (expected_size * expected_size))
    size_score = size_score / max(expected_size * expected_size, 1)

    fill_score = max(0, 0.6 - candidate["fill_density"])

    return distance_score + aspect_score + (0.25 * size_score) + fill_score


def _dark_component_candidates(
    thresh,
    bounds,
    expected_center,
    min_size,
    max_size,
    expected_size,
):
    x_min, y_min, x_max, y_max = [int(round(v)) for v in bounds]
    roi = thresh[y_min:y_max, x_min:x_max]
    num_labels, _, stats, centroids = cv2.connectedComponentsWithStats(
        roi,
        connectivity=8,
    )

    min_area = max(80, min_size * min_size * 0.35)
    candidates = []

    for label in range(1, num_labels):
        x, y, w, h, area = stats[label]
        if area < min_area:
            continue
        if w < min_size or h < min_size:
            continue
        if w > max_size or h > max_size:
            continue

        aspect_ratio = w / float(h)
        if not 0.35 <= aspect_ratio <= 3.0:
            continue

        bounding_area = w * h
        if bounding_area == 0:
            continue

        fill_density = area / float(bounding_area)
        if fill_density < 0.35:
            continue

        cX = int(round(x_min + centroids[label][0]))
        cY = int(round(y_min + centroids[label][1]))
        candidate = {
            "center": (cX, cY),
            "width": w,
            "height": h,
            "area": area,
            "fill_density": fill_density,
        }
        candidate["score"] = _score_registration_candidate(
            candidate,
            expected_center,
            expected_size,
        )
        candidates.append(candidate)

    return candidates


def _find_registration_mark_centers(thresh, img_w, img_h, layout=None):
    """Find registration mark centers using per-corner dark-component searches."""
    min_size, max_size, expected_size = _registration_size_bounds(img_w, img_h, layout)
    candidates = []
    corner_centers = []

    for expected_center, bounds in _expected_corner_regions(img_w, img_h):
        zone_candidates = _dark_component_candidates(
            thresh,
            bounds,
            expected_center,
            min_size,
            max_size,
            expected_size,
        )
        candidates.extend(candidate["center"] for candidate in zone_candidates)

        if zone_candidates:
            best_candidate = min(
                zone_candidates,
                key=lambda candidate: candidate["score"],
            )
            corner_centers.append(best_candidate["center"])

    return candidates, corner_centers


def _classify_answer_row(row_filled, layout=None):
    """Classify one question from (fill_ratio, letter) pairs."""
    resolved = get_layout() if layout is None else layout
    ranked = sorted(row_filled, reverse=True, key=lambda item: item[0])
    best_fill, best_letter = ranked[0]

    if best_fill < resolved.strong_mark_fill_ratio:
        return "BLANK"

    secondary_threshold = max(
        resolved.possible_secondary_fill_ratio,
        best_fill * resolved.possible_secondary_relative_ratio,
    )
    if any(fill >= secondary_threshold for fill, _ in ranked[1:]):
        return "AMBIGUOUS"

    return best_letter


def _score_image_diagnostic_identity(
    *,
    page_num,
    source_sha256=None,
    page_id=None,
):
    # Return opaque persistence identity for one score_image diagnostic set.
    if source_sha256 is None:
        source_sha256 = secrets.token_hex(32)
    if page_id is None:
        page_id = "local_score_image"
    source_page_number = (
        page_num
        if isinstance(page_num, int)
        and not isinstance(page_num, bool)
        and page_num >= 1
        else 1
    )
    return source_sha256, source_page_number, page_id


def _decode_small_qr_region_payloads(crop: np.ndarray) -> set[str]:
    """Decode all distinct raw QR texts from a bounded QR-region crop."""
    if (
        not isinstance(crop, np.ndarray)
        or crop.size == 0
        or crop.dtype != np.uint8
        or crop.ndim not in (2, 3)
    ):
        return set()
    discovered: set[str] = set()
    gray = _as_grayscale(crop)
    otsu = cv2.threshold(
        cv2.GaussianBlur(gray, (3, 3), 0),
        0,
        255,
        cv2.THRESH_BINARY | cv2.THRESH_OTSU,
    )[1]
    candidates: list[np.ndarray] = [crop, otsu]
    if crop.shape[0] * crop.shape[1] * 4 <= _MAX_UPSCALE_PIXELS:
        candidates.append(
            cv2.resize(crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_NEAREST)
        )

    zxing_available = True
    for candidate in candidates:
        try:
            detector = cv2.QRCodeDetector()
            ok, multi_values, _, _ = detector.detectAndDecodeMulti(candidate)
            if ok and multi_values:
                for value in multi_values:
                    if isinstance(value, str) and value:
                        discovered.add(value)
            else:
                single, _, _ = detector.detectAndDecode(candidate)
                if single:
                    discovered.add(single)
        except Exception:
            pass
        if zxing_available:
            try:
                zx = decode_qr_with_zxing(candidate)
            except Exception:
                zx = None
            if zx is not None:
                if zx.status == "unavailable":
                    zxing_available = False
                elif zx.has_candidates:
                    discovered.update(zx.payload_texts)
        if len(discovered) > 1:
            return discovered
    return discovered


def _box_border_alignment_score(
    warped_thresh: np.ndarray,
    layout: AnswerSheetLayout,
    question_count: int,
) -> float:
    """Measure printed choice-box perimeter ink alignment independently of student marks.

    Because answer sheets always print black rectangular outlines at exact
    template box coordinates (and those coordinates are strongly asymmetric
    under 180-degree rotation), perimeter ink alignment establishes orientation
    even on completely blank sheets without consulting the answer key or
    preferring filled bubbles.
    """
    h, w = warped_thresh.shape[:2]
    slots = layout.question_slots[: max(1, min(question_count, len(layout.question_slots)))]
    edge_scores: list[float] = []
    band = 2
    for slot in slots:
        for box in slot.boxes:
            x1 = max(0, box.x - band)
            x2 = min(w, box.x + box.size + band + 1)
            y1 = max(0, box.y - band)
            y2 = min(h, box.y + box.size + band + 1)
            if x2 <= x1 or y2 <= y1:
                continue
            top_edge = warped_thresh[
                max(0, box.y - band) : min(h, box.y + band + 1),
                box.x : min(w, box.x + box.size),
            ]
            bottom_edge = warped_thresh[
                max(0, box.y + box.size - band) : min(h, box.y + box.size + band + 1),
                box.x : min(w, box.x + box.size),
            ]
            left_edge = warped_thresh[
                box.y : min(h, box.y + box.size),
                max(0, box.x - band) : min(w, box.x + band + 1),
            ]
            right_edge = warped_thresh[
                box.y : min(h, box.y + box.size),
                max(0, box.x + box.size - band) : min(w, box.x + box.size + band + 1),
            ]
            hits = 0
            for strip, axis in (
                (top_edge, 0),
                (bottom_edge, 0),
                (left_edge, 1),
                (right_edge, 1),
            ):
                if strip.size == 0:
                    continue
                # Fraction of columns (horizontal edge) or rows (vertical edge)
                # containing at least one dark ink pixel within +/-2px of the border.
                coverage = float(np.mean(np.any(strip > 0, axis=axis)))
                if coverage >= 0.65:
                    hits += 1
            edge_scores.append(hits / 4.0)
    if not edge_scores:
        return 0.0
    return float(sum(edge_scores) / len(edge_scores))


def establish_warped_page_orientation(
    warped: np.ndarray,
    layout: AnswerSheetLayout,
    *,
    question_count: int,
    expected_qr_payload: str | None = None,
) -> PageOrientationDecision:
    """Establish whether a registration-warped page is upright (0) or rotated (180).

    Uses canonical primary/secondary QR placement as the primary signal and
    printed choice-box perimeter geometry as an answer-key-independent
    secondary signal. Fails closed on contradictory or insufficient evidence.
    """
    warped_180 = cv2.rotate(warped, cv2.ROTATE_180)
    qr_regions = (
        (layout.qr_x, layout.qr_y, layout.qr_size),
        (layout.secondary_qr_x, layout.secondary_qr_y, layout.secondary_qr_size),
    )

    payloads_by_angle: dict[int, set[str]] = {0: set(), 180: set()}
    for angle, oriented in ((0, warped), (180, warped_180)):
        for rx, ry, rsize in qr_regions:
            crop = _canonical_qr_crop(oriented, rx, ry, rsize)
            if crop is None:
                continue
            payloads_by_angle[angle].update(_decode_small_qr_region_payloads(crop))

    all_payloads = payloads_by_angle[0] | payloads_by_angle[180]
    if expected_qr_payload is not None and any(
        payload != expected_qr_payload for payload in all_payloads
    ):
        return PageOrientationDecision(
            status="contradictory",
            rotation_degrees=None,
            source="conflicting_qr_payload",
            qr_orientations=tuple(
                angle for angle in (0, 180) if payloads_by_angle[angle]
            ),
        )
    if len(all_payloads) > 1:
        return PageOrientationDecision(
            status="contradictory",
            rotation_degrees=None,
            source="conflicting_qr_payload",
            qr_orientations=tuple(
                angle for angle in (0, 180) if payloads_by_angle[angle]
            ),
        )

    qr_orientations = tuple(angle for angle in (0, 180) if payloads_by_angle[angle])
    if len(qr_orientations) > 1:
        return PageOrientationDecision(
            status="contradictory",
            rotation_degrees=None,
            source="contradictory_qr_orientation",
            qr_orientations=qr_orientations,
        )
    qr_angle = qr_orientations[0] if len(qr_orientations) == 1 else None

    gray_0 = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    thresh_0 = cv2.threshold(
        gray_0, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU
    )[1]
    thresh_180 = cv2.rotate(thresh_0, cv2.ROTATE_180)
    score_0 = _box_border_alignment_score(thresh_0, layout, question_count)
    score_180 = _box_border_alignment_score(thresh_180, layout, question_count)

    template_angle: int | None = None
    if score_0 >= 0.35 and (score_0 - score_180) >= 0.15:
        template_angle = 0
    elif score_180 >= 0.35 and (score_180 - score_0) >= 0.15:
        template_angle = 180

    if qr_angle is not None:
        if template_angle is not None and template_angle != qr_angle:
            return PageOrientationDecision(
                status="contradictory",
                rotation_degrees=None,
                source="qr_template_disagreement",
                qr_orientations=qr_orientations,
                upright_border_score=score_0,
                rotated_border_score=score_180,
            )
        source = "qr_and_template" if template_angle == qr_angle else "qr_position"
        return PageOrientationDecision(
            status="upright" if qr_angle == 0 else "rotated_180",
            rotation_degrees=qr_angle,
            source=source,
            qr_orientations=qr_orientations,
            upright_border_score=score_0,
            rotated_border_score=score_180,
        )

    if template_angle is not None:
        return PageOrientationDecision(
            status="upright" if template_angle == 0 else "rotated_180",
            rotation_degrees=template_angle,
            source="template_geometry",
            qr_orientations=(),
            upright_border_score=score_0,
            rotated_border_score=score_180,
        )

    return PageOrientationDecision(
        status="uncertain",
        rotation_degrees=None,
        source="insufficient_evidence",
        qr_orientations=(),
        upright_border_score=score_0,
        rotated_border_score=score_180,
    )


def score_image(
    img,
    answer_key,
    page_num=1,
    debug_dir=None,
    question_count=None,
    question_start=1,
    layout: AnswerSheetLayout | None = None,
    *,
    diagnostic_stem=None,
    diagnostic_source_sha256=None,
    diagnostic_page_id=None,
    diagnostic_warning_sink=None,
    write_diagnostics=True,
    raise_on_failure=False,
    expected_qr_payload: str | None = None,
    require_orientation: bool = False,
):
    """Scores a single pre-loaded OpenCV image and returns structured data."""
    if debug_dir is None and write_diagnostics:
        debug_dir = os.fspath(
            workspace.get_scoreform_workspace_root() / LOCAL_DEBUG_DIR
        )

    layout = get_layout() if layout is None else layout
    debug_img = img.copy()
    if question_count is None:
        question_count = _infer_question_count(answer_key, default=10)

    if not isinstance(question_count, int) or question_count < 1:
        question_count = 10
    if (
        not isinstance(question_start, int)
        or isinstance(question_start, bool)
        or question_start < 1
    ):
        question_start = 1

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    thresh = cv2.threshold(
        blurred,
        0,
        255,
        cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU,
    )[1]

    img_h, img_w = img.shape[:2]
    candidates, corner_centers = _find_registration_mark_centers(
        thresh, img_w, img_h, layout
    )

    # Draw debug information on debug_img
    for cX, cY in candidates:
        cv2.circle(debug_img, (cX, cY), 20, (255, 0, 0), 2)  # All candidates in blue

    for cX, cY in corner_centers:
        cv2.circle(debug_img, (cX, cY), 20, (0, 255, 0), 4)  # Selected corners in green

    diagnostic_paths: list[str] = []
    diagnostic_warnings: list[DiagnosticArtifactWarning] = []
    diagnostic_identity = None
    if write_diagnostics:
        # diagnostic_stem remains accepted for call compatibility only. It is
        # intentionally not a filesystem naming input.
        diagnostic_identity = _score_image_diagnostic_identity(
            page_num=page_num,
            source_sha256=diagnostic_source_sha256,
            page_id=diagnostic_page_id,
        )
        (
            diagnostic_source_sha256_value,
            diagnostic_source_page_number,
            diagnostic_page_id_value,
        ) = diagnostic_identity
        diagnostic = write_png_diagnostic_artifact(
            debug_img,
            diagnostic_root=debug_dir,
            kind="registration_marks",
            source_sha256=diagnostic_source_sha256_value,
            source_page_number=diagnostic_source_page_number,
            page_id=diagnostic_page_id_value,
        )
        if diagnostic.path is None:
            assert diagnostic.warning is not None
            diagnostic_warnings.append(diagnostic.warning)
            if diagnostic_warning_sink is not None:
                diagnostic_warning_sink(diagnostic.warning)
        else:
            diagnostic_paths.append(diagnostic.path)
            print(f"Saved {diagnostic.path}")

    if len(corner_centers) != 4:
        print(
            f"Error: Could not confidently detect 4 registration marks on page {page_num}.\n"
            f"Found {len(corner_centers)} marks out of {len(candidates)} candidates."
        )
        if raise_on_failure:
            raise ScoreFormPageScoringError(
                "Could not detect the four required registration marks.",
                diagnostic_paths=tuple(diagnostic_paths),
                diagnostic_warnings=tuple(diagnostic_warnings),
                diagnostic_code="registration_marks_missing",
            )
        return None

    print(f"Page {page_num} Selected Corner Centers: {corner_centers}")

    corner_centers = np.array(corner_centers, dtype="float32")
    rect = order_points(corner_centers)

    # Compute perspective transform
    M = cv2.getPerspectiveTransform(rect, layout.dst_points)
    warped = cv2.warpPerspective(img, M, (layout.img_width, layout.img_height))

    orientation = establish_warped_page_orientation(
        warped,
        layout,
        question_count=question_count,
        expected_qr_payload=expected_qr_payload,
    )
    if orientation.status == "contradictory":
        if raise_on_failure:
            raise ScoreFormPageScoringError(
                "Contradictory physical page orientation evidence was detected.",
                diagnostic_paths=tuple(diagnostic_paths),
                diagnostic_warnings=tuple(diagnostic_warnings),
                diagnostic_code="orientation_contradictory",
            )
        return None
    if orientation.status == "uncertain" and require_orientation:
        if raise_on_failure:
            raise ScoreFormPageScoringError(
                "Could not establish physical page orientation safely.",
                diagnostic_paths=tuple(diagnostic_paths),
                diagnostic_warnings=tuple(diagnostic_warnings),
                diagnostic_code="orientation_uncertain",
            )
        return None
    if orientation.status == "rotated_180":
        warped = cv2.rotate(warped, cv2.ROTATE_180)

    warped_gray = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    warped_thresh = cv2.threshold(
        warped_gray,
        0,
        255,
        cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU,
    )[1]

    score = 0
    results = []

    # Check each question
    for i, slot in enumerate(layout.question_slots[:question_count]):
        row_filled = []

        for box in slot.boxes:
            # Extract ROI for the box.
            # Inset avoids counting the black border of the box itself.
            inset = layout.mark_inset
            roi = warped_thresh[
                box.y + inset : box.y + box.size - inset,
                box.x + inset : box.x + box.size - inset,
            ]

            # Count white pixels (filled area)
            filled_pixels = cv2.countNonZero(roi)
            total_pixels = roi.shape[0] * roi.shape[1]
            fill_ratio = filled_pixels / total_pixels
            row_filled.append((fill_ratio, box.choice))

        answer = _classify_answer_row(row_filled, layout)

        # Score it
        correct = False
        question_number = question_start + i
        if answer == answer_key.get(question_number, ""):
            score += 1
            correct = True

        results.append(
            {
                "Q": question_number,
                "Answer": answer,
                "Correct": correct,
            }
        )

    print(f"\n--- Page {page_num} Final Score: {score}/{question_count} ---")
    for r in results:
        print(f"Q{r['Q']}: {r['Answer']} ({'Correct' if r['Correct'] else 'Wrong'})")

    # Save a debug image
    if write_diagnostics:
        assert diagnostic_identity is not None
        diagnostic = write_png_diagnostic_artifact(
            warped,
            diagnostic_root=debug_dir,
            kind="warped_page",
            source_sha256=diagnostic_source_sha256_value,
            source_page_number=diagnostic_source_page_number,
            page_id=diagnostic_page_id_value,
        )
        if diagnostic.path is None:
            assert diagnostic.warning is not None
            diagnostic_warnings.append(diagnostic.warning)
            if diagnostic_warning_sink is not None:
                diagnostic_warning_sink(diagnostic.warning)
        else:
            diagnostic_paths.append(diagnostic.path)
            print(f"Saved {diagnostic.path} for visual verification.\n")

    return {
        "page_num": page_num,
        "score": score,
        "total_points": question_count,
        "answers": results,
        "orientation": orientation.status,
        "orientation_rotation": orientation.rotation_degrees,
        "orientation_source": orientation.source,
        "diagnostic_paths": tuple(diagnostic_paths),
        "diagnostic_warnings": tuple(diagnostic_warnings),
    }


def process_file(file_path, answer_key):
    """Processes a file, checking if it is a PDF or an image, and scores it.
    Returns list-compatible results with manual scoring failure accounting."""

    all_results = ManualScoringResults()
    summary = all_results.summary
    if not os.path.exists(file_path):
        print(f"Error: File {file_path} does not exist.")
        summary.record_failure(None, f"Input file does not exist: {file_path}")
        return all_results

    ext = os.path.splitext(file_path)[1].lower()

    if ext == ".pdf":
        try:
            from pdf2image import convert_from_path
            from pdf2image.exceptions import PDFInfoNotInstalledError
        except ImportError:
            print("Error: The 'pdf2image' module is not installed.")
            print("Please run: pip install pdf2image")
            summary.record_failure(None, "PDF processing support is not installed.")
            return all_results

        print("PDF detected. Converting pages to images...")

        try:
            pages = convert_from_path(file_path)

            for page_num, page in enumerate(pages, start=1):
                summary.record_processed_page()
                print(f"Scoring Page {page_num}...")

                try:
                    # Convert PIL image to OpenCV format (RGB to BGR)
                    open_cv_image = cv2.cvtColor(np.array(page), cv2.COLOR_RGB2BGR)
                    res = score_image(
                        open_cv_image,
                        answer_key,
                        page_num,
                        question_count=_infer_question_count(answer_key, default=10),
                    )
                    if res:
                        # Attach source file information to each page result
                        res["source_file"] = file_path
                        all_results.append(res)
                        summary.record_scored_page()
                    else:
                        reason = "registration/corner detection failed."
                        print(f"Page {page_num}: {reason}")
                        summary.record_failure(page_num, reason)
                except Exception as e:
                    reason = f"page processing failed: {e}"
                    print(f"Page {page_num}: {reason}")
                    summary.record_failure(page_num, reason)

        except PDFInfoNotInstalledError:
            print("Error: Poppler is not installed or not in PATH.")
            print(
                "Please install Poppler and add its 'bin' folder to your system PATH."
            )
            print("Then test with: pdftoppm -h")
            summary.record_failure(None, "PDF conversion failed because Poppler is unavailable.")

        except Exception as e:
            print(f"Error while processing PDF: {e}")
            summary.record_failure(None, f"PDF conversion/processing failed: {e}")

    elif ext in [".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".tif"]:
        summary.record_processed_page()
        try:
            img = cv2.imread(file_path)
        except Exception as e:
            reason = f"image could not be read or loaded: {e}"
            print(f"Page 1: {reason}")
            summary.record_failure(1, reason)
            return all_results

        if img is None:
            print(f"Error: Could not read image {file_path}")
            summary.record_failure(1, "image could not be read or loaded.")
            return all_results

        print("Scoring Image...")
        try:
            res = score_image(
                img,
                answer_key,
                page_num=1,
                question_count=_infer_question_count(answer_key, default=10),
            )
            if res:
                res["source_file"] = file_path
                all_results.append(res)
                summary.record_scored_page()
            else:
                reason = "registration/corner detection failed."
                print(f"Page 1: {reason}")
                summary.record_failure(1, reason)
        except Exception as e:
            reason = f"page processing failed: {e}"
            print(f"Page 1: {reason}")
            summary.record_failure(1, reason)

    else:
        print(
            f"Error: Unsupported file extension '{ext}'. "
            "Please provide a PDF or an image."
        )
        summary.record_failure(None, f"Unsupported input type: {ext or '(none)'}")

    return all_results


def _try_decode_qr(detector, img):
    """Return decoded QR payload text, or None when no QR is detected."""
    data, _, _ = detector.detectAndDecode(img)
    if data:
        return data
    return None


def _as_grayscale(img):
    if len(img.shape) == 2:
        return img
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def _qr_preprocess_attempts(img):
    """Yield a bounded set of QR decode images from least to most processed."""
    yield "raw", img

    gray = _as_grayscale(img)
    if len(img.shape) != 2:
        yield "grayscale", gray

    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    yield "otsu threshold", cv2.threshold(
        blurred,
        0,
        255,
        cv2.THRESH_BINARY | cv2.THRESH_OTSU,
    )[1]
    yield "otsu inverted threshold", cv2.threshold(
        blurred,
        0,
        255,
        cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU,
    )[1]
    yield "adaptive threshold", cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        5,
    )
    yield "binary threshold", cv2.threshold(gray, 160, 255, cv2.THRESH_BINARY)[1]

    h, w = img.shape[:2]
    for scale in (1.5, 2.0, 3.0):
        scaled_pixels = int(round(h * scale)) * int(round(w * scale))
        if scaled_pixels > _MAX_UPSCALE_PIXELS:
            continue
        yield (
            f"{scale:g}x upscale",
            cv2.resize(
                img,
                None,
                fx=scale,
                fy=scale,
                interpolation=cv2.INTER_CUBIC,
            ),
        )
        yield (
            f"grayscale {scale:g}x upscale",
            cv2.resize(
                gray,
                None,
                fx=scale,
                fy=scale,
                interpolation=cv2.INTER_CUBIC,
            ),
        )


def _expected_qr_crop_candidates(img):
    """Yield named upper-right crops around the ScoreForm template QR location."""
    h, w = img.shape[:2]
    crop_bounds = [
        ("broad_1", 0.58, 0.00, 1.00, 0.38),
        ("broad_2", 0.50, 0.00, 1.00, 0.48),
        ("broad_3", 0.65, 0.04, 0.98, 0.30),
        ("tight", 0.68, 0.06, 0.92, 0.28),
    ]

    for label, x1f, y1f, x2f, y2f in crop_bounds:
        x1 = max(0, int(w * x1f))
        y1 = max(0, int(h * y1f))
        x2 = min(w, int(w * x2f))
        y2 = min(h, int(h * y2f))
        if x2 > x1 and y2 > y1:
            yield label, img[y1:y2, x1:x2]


def _expected_qr_crops(img):
    """Yield upper-right crop images for backward-compatible callers."""
    for _, crop in _expected_qr_crop_candidates(img):
        yield crop


def _pad_qr_crop(crop, border_fraction=0.15):
    """Add a white quiet-zone border around a QR crop."""
    border = max(4, int(round(max(crop.shape[:2]) * border_fraction)))
    fill = 255 if len(crop.shape) == 2 else (255, 255, 255)
    return cv2.copyMakeBorder(
        crop,
        border,
        border,
        border,
        border,
        cv2.BORDER_CONSTANT,
        value=fill,
    )


def _rotate_qr_crop(crop, angle):
    """Rotate a QR crop around its center using a white background."""
    h, w = crop.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    fill = 255 if len(crop.shape) == 2 else (255, 255, 255)
    return cv2.warpAffine(
        crop,
        matrix,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=fill,
    )


def _tight_qr_crop_attempts(crop):
    """Yield bounded enhanced attempts for the known ScoreForm QR region."""
    gray = _as_grayscale(crop)
    normalized = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    threshold = cv2.threshold(
        cv2.GaussianBlur(gray, (3, 3), 0),
        0,
        255,
        cv2.THRESH_BINARY | cv2.THRESH_OTSU,
    )[1]
    adaptive = cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        12,
    )
    kernel = np.ones((2, 2), dtype=np.uint8)
    opened = cv2.morphologyEx(threshold, cv2.MORPH_OPEN, kernel)
    closed = cv2.morphologyEx(threshold, cv2.MORPH_CLOSE, kernel)

    prepared = [
        ("grayscale normalized", normalized),
        ("otsu threshold", threshold),
        ("adaptive shadow threshold", adaptive),
        ("otsu opened", opened),
        ("otsu closed", closed),
    ]
    for label, candidate in prepared:
        yield label, candidate
        ch, cw = candidate.shape[:2]
        for scale in (4.0, 5.0):
            if int(round(ch * scale)) * int(round(cw * scale)) > _MAX_UPSCALE_PIXELS:
                continue
            yield (
                f"{label} {scale:g}x upscale",
                cv2.resize(
                    candidate,
                    None,
                    fx=scale,
                    fy=scale,
                    interpolation=cv2.INTER_CUBIC,
                ),
            )

    for label, candidate in [("raw", crop), *prepared]:
        padded = _pad_qr_crop(candidate)
        yield f"{label} padded", padded
        ph, pw = padded.shape[:2]
        for scale in (2.0, 3.0, 4.0, 5.0):
            if int(round(ph * scale)) * int(round(pw * scale)) > _MAX_UPSCALE_PIXELS:
                continue
            yield (
                f"{label} padded {scale:g}x upscale",
                cv2.resize(
                    padded,
                    None,
                    fx=scale,
                    fy=scale,
                    interpolation=cv2.INTER_CUBIC,
                ),
            )

    padded_normalized = _pad_qr_crop(normalized)
    for angle in (-3, -2, -1, 1, 2, 3):
        rotated = _rotate_qr_crop(padded_normalized, angle)
        yield (
            f"grayscale normalized padded rotated {angle:+g} degrees 3x upscale",
            cv2.resize(
                rotated,
                None,
                fx=3.0,
                fy=3.0,
                interpolation=cv2.INTER_CUBIC,
            ),
        )


def warp_image_for_qr_fallback(img, layout: AnswerSheetLayout | None = None):
    """Warp a raw scan to canonical template space using its 4 registration marks.

    Returns the warped BGR image when all 4 corner registration marks are
    confidently detected, or None otherwise. Never writes diagnostic files.
    """
    if (
        not isinstance(img, np.ndarray)
        or img.size == 0
        or img.dtype != np.uint8
        or img.ndim not in (2, 3)
    ):
        return None
    resolved = get_layout() if layout is None else layout
    gray = _as_grayscale(img)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    thresh = cv2.threshold(
        blurred,
        0,
        255,
        cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU,
    )[1]
    img_h, img_w = img.shape[:2]
    _, corner_centers = _find_registration_mark_centers(
        thresh, img_w, img_h, resolved
    )
    if len(corner_centers) != 4:
        return None
    rect = order_points(np.array(corner_centers, dtype="float32"))
    matrix = cv2.getPerspectiveTransform(rect, resolved.dst_points)
    return cv2.warpPerspective(
        img,
        matrix,
        (resolved.img_width, resolved.img_height),
    )


def _canonical_qr_crop(
    warped,
    qr_x: int,
    qr_y: int,
    qr_size: int,
):
    """Extract a generously padded crop around a template QR region."""
    margin = max(40, int(round(qr_size * 0.45)))
    x1 = max(0, qr_x - margin)
    y1 = max(0, qr_y - margin)
    x2 = min(warped.shape[1], qr_x + qr_size + margin)
    y2 = min(warped.shape[0], qr_y + qr_size + margin)
    if x2 <= x1 or y2 <= y1:
        return None
    return warped[y1:y2, x1:x2]


def _expected_secondary_qr_crop_candidates(
    img,
    layout: AnswerSheetLayout | None = None,
):
    """Yield lower-margin crops derived from layout secondary QR geometry."""
    resolved = get_layout() if layout is None else layout
    h, w = img.shape[:2]
    x1_norm = resolved.secondary_qr_x / float(resolved.img_width)
    y1_norm = resolved.secondary_qr_y / float(resolved.img_height)
    x2_norm = (resolved.secondary_qr_x + resolved.secondary_qr_size) / float(
        resolved.img_width
    )
    y2_norm = (resolved.secondary_qr_y + resolved.secondary_qr_size) / float(
        resolved.img_height
    )
    crop_specs = (
        ("secondary_tight", 0.05, 0.04),
        ("secondary_broad", 0.12, 0.08),
    )
    for label, pad_x, pad_y in crop_specs:
        x1 = max(0, int(w * max(0.0, x1_norm - pad_x)))
        y1 = max(0, int(h * max(0.0, y1_norm - pad_y)))
        x2 = min(w, int(w * min(1.0, x2_norm + pad_x)))
        y2 = min(h, int(h * min(1.0, y2_norm + pad_y)))
        if x2 > x1 and y2 > y1:
            yield label, img[y1:y2, x1:x2]


def warped_qr_fallback_candidates(img, layout: AnswerSheetLayout | None = None):
    """Yield registration-warped, secondary-QR, and 180-degree QR crops as fallback.

    Only intended for pages where raw primary QR detection failed (e.g. skewed,
    shifted, upside-down, or primary-QR-damaged scans).
    """
    resolved = get_layout() if layout is None else layout
    warped = warp_image_for_qr_fallback(img, resolved)
    if warped is not None:
        qr_regions = (
            ("qr", resolved.qr_x, resolved.qr_y, resolved.qr_size),
            (
                "secondary-qr",
                resolved.secondary_qr_x,
                resolved.secondary_qr_y,
                resolved.secondary_qr_size,
            ),
        )
        orientations = (
            ("warped", warped),
            ("warped-180", cv2.rotate(warped, cv2.ROTATE_180)),
        )
        for prefix, oriented in orientations:
            for region_label, rx, ry, rsize in qr_regions:
                crop = _canonical_qr_crop(oriented, rx, ry, rsize)
                if crop is None:
                    continue
                gray = _as_grayscale(crop)
                otsu = cv2.threshold(
                    cv2.GaussianBlur(gray, (3, 3), 0),
                    0,
                    255,
                    cv2.THRESH_BINARY | cv2.THRESH_OTSU,
                )[1]
                adaptive = cv2.adaptiveThreshold(
                    gray,
                    255,
                    cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                    cv2.THRESH_BINARY,
                    31,
                    10,
                )
                yield f"{prefix} {region_label} crop", crop
                yield f"{prefix} {region_label} crop 2x", cv2.resize(
                    crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_NEAREST
                )
                yield f"{prefix} {region_label} crop otsu", otsu
                yield f"{prefix} {region_label} crop adaptive", adaptive
        return

    # If 4 registration marks were not found (e.g. clipped margins), still check
    # unwarped secondary-QR crops and upside-down (180-degree) crops.
    if isinstance(img, np.ndarray) and img.size > 0 and img.ndim in (2, 3):
        for label, crop in _expected_secondary_qr_crop_candidates(img):
            yield label, crop
            yield f"{label} 2x", cv2.resize(
                crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_NEAREST
            )
        rotated_180 = cv2.rotate(img, cv2.ROTATE_180)
        crops = dict(_expected_qr_crop_candidates(rotated_180))
        tight = crops.get("tight")
        if tight is not None:
            yield "rotated-180 tight", tight
            yield "rotated-180 tight 2x", cv2.resize(
                tight, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_NEAREST
            )
        broad = crops.get("broad_1")
        if broad is not None:
            yield "rotated-180 broad", broad
        for label, crop in _expected_secondary_qr_crop_candidates(rotated_180):
            yield f"rotated-180 {label}", crop


def _qr_candidate_images(img):
    for label, candidate in _qr_preprocess_attempts(img):
        yield label, candidate

    for crop_index, (crop_label, crop) in enumerate(
        _expected_qr_crop_candidates(img),
        start=1,
    ):
        for label, candidate in _qr_preprocess_attempts(crop):
            yield f"crop {crop_index} ({crop_label}) {label}", candidate
        if crop_label == "tight":
            for label, candidate in _tight_qr_crop_attempts(crop):
                yield f"crop {crop_index} ({crop_label}) {label}", candidate


def _sanitize_output_stem(file_path):
    stem = os.path.splitext(os.path.basename(os.fspath(file_path or "scan")))[0]
    sanitized = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")
    return sanitized or "scan"


def _dated_local_output_dir(category, now=None, workspace_root=None):
    timestamp = now or datetime.datetime.now()
    if workspace_root is None:
        workspace_root = workspace.get_scoreform_workspace_root()
    output_dir = os.fspath(
        workspace_root.joinpath(
            LOCAL_OUTPUTS_DIR,
            category,
            timestamp.strftime("%Y-%m-%d"),
        )
    )
    os.makedirs(output_dir, exist_ok=True)
    return output_dir


def _write_diagnostic_image(path, image):
    output_path, error = _write_diagnostic_image_with_status(path, image)
    if error is not None:
        print(f"Warning: {error}")
    return output_path


def _write_diagnostic_image_with_status(path, image):
    output_path = non_overwriting_path(path)
    try:
        written = cv2.imwrite(output_path, image)
    except Exception as error:
        failure = ScoreFormQrDiagnosticWriteError(
            f"Could not save QR failure diagnostic image {output_path}: {error}"
        )
        failure.__cause__ = error
        return None, failure
    if written:
        return output_path, None
    return None, ScoreFormQrDiagnosticWriteError(
        f"Could not save QR failure diagnostic image: {output_path}"
    )


def _full_page_diagnostics_enabled():
    value = os.environ.get(FULL_PAGE_DIAGNOSTICS_ENV, "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def save_qr_failure_diagnostics(
    img,
    file_path,
    page_num,
    now=None,
    workspace_root=None,
):
    """Save privacy-minimized QR failure images and return their paths."""
    result = save_qr_failure_diagnostics_with_status(
        img,
        file_path,
        page_num,
        now=now,
        workspace_root=workspace_root,
    )
    for error in result.errors:
        print(f"Warning: {error}")
    return list(result.paths)


def save_qr_failure_diagnostics_with_status(
    img,
    file_path,
    page_num,
    now=None,
    workspace_root=None,
):
    """Write QR diagnostics and preserve immutable paths and write failures."""
    if img is None:
        return QrDiagnosticWriteResult()

    try:
        output_dir = _dated_local_output_dir(
            "qr_failures",
            now=now,
            workspace_root=workspace_root,
        )
    except OSError as error:
        failure = ScoreFormQrDiagnosticWriteError(
            f"Could not create QR failure diagnostic folder: {error}"
        )
        failure.__cause__ = error
        return QrDiagnosticWriteResult(errors=(failure,))
    stem = f"{_sanitize_output_stem(file_path)}_page_{page_num}"
    images = []
    crops = dict(_expected_qr_crop_candidates(img))

    for crop_label in ("broad_1", "broad_3", "tight"):
        crop = crops.get(crop_label)
        if crop is not None:
            suffix = "qr_region" if crop_label == "broad_1" else f"qr_region_{crop_label}"
            images.append((f"{stem}_{suffix}.png", crop))

    tight_crop = crops.get("tight")
    if tight_crop is not None:
        gray = _as_grayscale(tight_crop)
        threshold = cv2.threshold(
            cv2.GaussianBlur(gray, (3, 3), 0),
            0,
            255,
            cv2.THRESH_BINARY | cv2.THRESH_OTSU,
        )[1]
        padded = _pad_qr_crop(threshold)
        padded_5x = cv2.resize(
            padded,
            None,
            fx=5.0,
            fy=5.0,
            interpolation=cv2.INTER_CUBIC,
        )
        images.extend(
            [
                (f"{stem}_qr_crop_tight_threshold.png", threshold),
                (f"{stem}_qr_crop_tight_threshold_padded_5x.png", padded_5x),
            ]
        )

    if _full_page_diagnostics_enabled():
        images.append((f"{stem}_full_page_debug.png", img))

    saved_paths = []
    write_errors = []
    for filename, image in images:
        saved_path, write_error = _write_diagnostic_image_with_status(
            os.path.join(output_dir, filename),
            image,
        )
        if saved_path:
            saved_paths.append(saved_path)
        if write_error is not None:
            write_errors.append(write_error)

    if saved_paths:
        print(f"Saved QR failure diagnostics to {output_dir}")
    return QrDiagnosticWriteResult(tuple(saved_paths), tuple(write_errors))
