"""SHA-256 duplicate-scan preflight detection using existing Core provenance."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pds_core.scan_routes import routing_review_dir, scans_source_dir

_HASH_CHUNK_BYTES = 65_536

DuplicateMatchKind = Literal["retained_source", "review_record", "batch_duplicate"]


@dataclass(frozen=True, slots=True)
class DuplicateScanMatch:
    """One verified prior or in-batch occurrence with identical SHA-256 bytes."""

    source_sha256: str
    matched_kind: DuplicateMatchKind
    matched_filename: str
    matched_relative_path: str | None = None
    matched_date: str | None = None
    matched_scan_id: str | None = None


@dataclass(frozen=True, slots=True)
class DuplicateScanPreflightResult:
    """Read-only SHA-256 duplicate-content preflight summary for one input file."""

    input_path: Path
    source_filename: str
    source_sha256: str
    matches: tuple[DuplicateScanMatch, ...] = ()

    @property
    def is_duplicate(self) -> bool:
        return bool(self.matches)


def compute_file_sha256(path: Path) -> str:
    """Return lowercase hex SHA-256 for an existing regular non-symlink file."""
    if not isinstance(path, Path):
        path = Path(path)
    if path.is_symlink():
        raise ValueError("Symlinked scan files are not allowed.")
    resolved = path.resolve(strict=True)
    if not resolved.is_file():
        raise ValueError("Duplicate preflight requires a regular file.")
    digest = hashlib.sha256()
    with resolved.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _find_retained_source_matches(
    workspace_root: Path,
    target_sha256: str,
    target_size: int,
) -> list[DuplicateScanMatch]:
    matches: list[DuplicateScanMatch] = []
    source_root = scans_source_dir(workspace_root)
    if not source_root.exists() or not source_root.is_dir() or source_root.is_symlink():
        return matches

    root_resolved = workspace_root.resolve(strict=False)
    try:
        date_dirs = sorted(source_root.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return matches

    for date_dir in date_dirs:
        if date_dir.is_symlink() or not date_dir.is_dir():
            continue
        try:
            files = sorted(date_dir.iterdir(), key=lambda entry: entry.name)
        except OSError:
            continue
        for candidate in files:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            try:
                if candidate.stat().st_size != target_size:
                    continue
                candidate_sha = compute_file_sha256(candidate)
            except (OSError, ValueError):
                continue
            if candidate_sha != target_sha256:
                continue
            try:
                relative = candidate.resolve(strict=False).relative_to(
                    root_resolved
                ).as_posix()
            except (OSError, RuntimeError, ValueError):
                relative = candidate.name
            matches.append(
                DuplicateScanMatch(
                    source_sha256=target_sha256,
                    matched_kind="retained_source",
                    matched_filename=candidate.name,
                    matched_relative_path=relative,
                    matched_date=date_dir.name,
                )
            )
    return matches


def _find_review_record_matches(
    workspace_root: Path,
    target_sha256: str,
    *,
    seen_relative_paths: set[str],
) -> list[DuplicateScanMatch]:
    matches: list[DuplicateScanMatch] = []
    review_root = routing_review_dir(workspace_root)
    if not review_root.exists() or not review_root.is_dir() or review_root.is_symlink():
        return matches

    seen_scan_ids: set[str] = set()
    try:
        entries = sorted(review_root.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return matches

    for entry in entries:
        if entry.is_symlink() or not entry.is_file() or entry.suffix.lower() != ".json":
            continue
        try:
            payload = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("source_sha256") != target_sha256:
            continue
        retained_path = payload.get("retained_source_path")
        if isinstance(retained_path, str) and retained_path in seen_relative_paths:
            continue
        scan_id = payload.get("source_scan_id")
        if isinstance(scan_id, str) and scan_id:
            if scan_id in seen_scan_ids:
                continue
            seen_scan_ids.add(scan_id)
        filename = payload.get("source_filename")
        created_at = payload.get("created_at")
        matched_date = (
            created_at[:10]
            if isinstance(created_at, str) and len(created_at) >= 10
            else None
        )
        matches.append(
            DuplicateScanMatch(
                source_sha256=target_sha256,
                matched_kind="review_record",
                matched_filename=filename if isinstance(filename, str) and filename else entry.name,
                matched_relative_path=retained_path if isinstance(retained_path, str) else None,
                matched_date=matched_date,
                matched_scan_id=scan_id if isinstance(scan_id, str) else None,
            )
        )
    return matches


def check_duplicate_scan_content(
    input_file: str | Path,
    *,
    workspace_root: Path,
    prior_batch_hashes: Mapping[str, str] | None = None,
) -> DuplicateScanPreflightResult:
    """Check whether input_file has identical SHA-256 bytes to prior scans or batch items."""
    path = Path(os.fspath(input_file))
    resolved = path.resolve(strict=True)
    target_size = resolved.stat().st_size
    target_sha256 = compute_file_sha256(resolved)

    matches: list[DuplicateScanMatch] = []
    if prior_batch_hashes and target_sha256 in prior_batch_hashes:
        matches.append(
            DuplicateScanMatch(
                source_sha256=target_sha256,
                matched_kind="batch_duplicate",
                matched_filename=prior_batch_hashes[target_sha256],
            )
        )

    retained_matches = _find_retained_source_matches(
        workspace_root,
        target_sha256,
        target_size,
    )
    matches.extend(retained_matches)

    seen_paths = {
        item.matched_relative_path
        for item in retained_matches
        if item.matched_relative_path
    }
    matches.extend(
        _find_review_record_matches(
            workspace_root,
            target_sha256,
            seen_relative_paths=seen_paths,
        )
    )

    return DuplicateScanPreflightResult(
        input_path=resolved,
        source_filename=path.name,
        source_sha256=target_sha256,
        matches=tuple(matches),
    )


def check_duplicate_scan_batch(
    input_files: Sequence[str | Path],
    *,
    workspace_root: Path,
) -> tuple[DuplicateScanPreflightResult, ...]:
    """Check a sequence of scan files for both workspace and intra-batch duplicates."""
    seen_in_batch: dict[str, str] = {}
    results: list[DuplicateScanPreflightResult] = []
    for item in input_files:
        preflight = check_duplicate_scan_content(
            item,
            workspace_root=workspace_root,
            prior_batch_hashes=seen_in_batch,
        )
        results.append(preflight)
        seen_in_batch.setdefault(preflight.source_sha256, preflight.source_filename)
    return tuple(results)


def format_duplicate_scan_warning(preflight: DuplicateScanPreflightResult) -> str:
    """Format a clear teacher-facing warning for an identical-content scan file."""
    if not preflight.is_duplicate:
        return ""
    lines = [
        f"Warning: '{preflight.source_filename}' has identical file contents "
        "(matching SHA-256) to an already-seen scan:"
    ]
    for match in preflight.matches[:3]:
        if match.matched_kind == "batch_duplicate":
            lines.append(
                f"  - Earlier file in this batch: {match.matched_filename}"
            )
        elif match.matched_kind == "retained_source":
            date_suffix = f" (ingested {match.matched_date})" if match.matched_date else ""
            lines.append(
                f"  - Retained scan: {match.matched_filename}{date_suffix}"
            )
        else:
            date_suffix = f" ({match.matched_date})" if match.matched_date else ""
            lines.append(
                f"  - Earlier review record for: {match.matched_filename}{date_suffix}"
            )
    if len(preflight.matches) > 3:
        lines.append(f"  - ... and {len(preflight.matches) - 3} more matching record(s)")
    lines.append(
        "Reprocessing will not overwrite existing scored results, but may create "
        "additional review items for pages that still cannot be decoded."
    )
    return "\n".join(lines)
