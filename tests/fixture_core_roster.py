"""Test-only synthetic class roster setup via the owning Core writer."""
from pathlib import Path

from pds_core.classes import write_class_roster
from pds_core.rosters import create_roster, write_roster
from pds_core.routes import class_roster_path


def seed_core_roster(root, roster):
    path = class_roster_path(root, roster["class_id"])
    if not path.exists():
        write_class_roster(root, create_roster(roster["class_id"], roster["students"]))
    return path


def seed_roster_csv(path, class_id, period, students):
    # Explicit synthetic fixtures may intentionally disagree with their folder ID.
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = [dict(row, period=period) for row in students]
    return write_roster(target, create_roster(class_id, rows), overwrite=True)
