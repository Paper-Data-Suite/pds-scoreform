"""Disabled native pair publication; bounded historical metadata recovery."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Mapping, Sequence


class ClassPairCommitError(RuntimeError):
    """Class-file update failed; ``partial`` requires operator reconciliation."""

    def __init__(self, message: str, *, partial: bool = False) -> None:
        super().__init__(message)
        self.partial = partial


def _snapshot(path: Path) -> bytes | None:
    """Read an existing canonical file, refusing links and non-files."""
    if path.is_symlink():
        raise ClassPairCommitError("Canonical class file is a symbolic link.")
    if not path.exists():
        return None
    if not path.is_file():
        raise ClassPairCommitError("Canonical class path is not a regular file.")
    try:
        return path.read_bytes()
    except OSError as error:
        raise ClassPairCommitError("Could not inspect existing class file.") from error


def _restore_if_unchanged(
    path: Path, *, previous: bytes | None, committed: bytes
) -> None:
    """Revert only a known successful write, never another writer's changes."""
    if _snapshot(path) != committed:
        raise ClassPairCommitError(
            "Class metadata changed during recovery; manual reconciliation required.",
            partial=True,
        )
    if previous is None:
        path.unlink()
        return

    staged: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.restore-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            staged = Path(handle.name)
            handle.write(previous)
            handle.flush()
            os.fsync(handle.fileno())
        # A final check protects against observed intervening changes. It is
        # still not a substitute for locking writers that do not coordinate.
        if _snapshot(path) != committed:
            raise ClassPairCommitError(
                "Class metadata changed during recovery; manual reconciliation required.",
                partial=True,
            )
        os.replace(staged, path)
        staged = None
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def commit_class_pair(
    *,
    workspace_root: str | Path,
    class_id: str,
    period: str,
    students: Sequence[Mapping[str, str]],
    school_year: str,
    overwrite: bool = False,
) -> dict[str, str]:
    """Refuse new paired publication until an atomic Core contract qualifies."""
    from scoreform.roster_write_policy import NATIVE_ROSTER_REFUSAL

    raise ClassPairCommitError(NATIVE_ROSTER_REFUSAL)
