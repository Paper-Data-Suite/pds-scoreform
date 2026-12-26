"""Interim #232 policy: ScoreForm is not an authorized shared roster writer.

This module intentionally does not probe a private Core history layout to grant
write authority. Older supported Core wheels lack the reviewed-writer contract.
Only standalone CSV export remains; canonical writes require Core classroom
administration, not a ScoreForm fallback.
"""
import stat
from pathlib import Path

NATIVE_ROSTER_REFUSAL = (
    "ScoreForm roster saves are disabled pending Core compatibility qualification. "
    "Use PDS Core Workspace & Classroom Management, then reopen ScoreForm."
)


def _canonical_shape(path: Path) -> bool:
    parts = tuple(part.casefold() for part in path.parts)
    return len(parts) >= 3 and parts[-3] == "classes" and parts[-1] == "roster.csv"


def validate_standalone_roster_destination(path: str | Path) -> None:
    """Refuse canonical paths, redirected ancestry and hard-linked destinations.

    This is an application guard, not an OS sandbox or a cross-process lock.
    The caller must not use a concurrent untrusted filesystem.
    """
    target = Path(path).expanduser().absolute()
    resolved = target.resolve(strict=False)
    if _canonical_shape(target) or _canonical_shape(resolved):
        raise ValueError(NATIVE_ROSTER_REFUSAL)
    for element in (target, *target.parents):
        try:
            info = element.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise ValueError("Redirected roster export paths are not supported.")
        if element == target:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Roster export destination must be a standalone file.")
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError("Roster export parent is not a directory.")
