"""Protect shared roster authority on all ScoreForm entry points."""

import pytest
from pds_core.classes import write_class_roster
from pds_core.rosters import create_roster

from scoreform import class_pair_commit, folders, roster_workflows, workflows
from scoreform.class_pair_recovery import JOURNAL_NAME
from scoreform.work_paths import scoreform_work_paths

ROWS = [{"student_id": "0001", "first_name": "Synthetic", "last_name": "Learner", "period": "1"}]
ROSTER = {"class_id": "class1", "students": ROWS}
ASSIGNMENT = {
    "assignment_id": "quiz", "title": "Fictional", "question_count": 1,
    "choices": ["A", "B", "C", "D"], "answer_key": {"1": "A"}, "standards": {"1": []},
}


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file() and not p.is_symlink()}


@pytest.mark.parametrize("state", ["missing_class", "missing_roster", "history", "pending_pair"])
def test_generate_setup_refuses_missing_canonical_roster(tmp_path, state, capsys):
    paths = scoreform_work_paths(tmp_path, "class1", "quiz")
    if state != "missing_class":
        paths.roster_path.parent.mkdir(parents=True)
        if state == "history":
            (paths.roster_path.parent / "enrollment_history").mkdir()
        if state == "pending_pair":
            (paths.roster_path.parent / JOURNAL_NAME).write_text("synthetic invalid journal")
    before = snapshot(tmp_path)
    assert folders.setup_assignment_folder(ROSTER, ASSIGNMENT, workspace_root=tmp_path) is None
    assert before == snapshot(tmp_path)
    assert not paths.work_root.exists()
    assert "Error:" in capsys.readouterr().out


def test_existing_roster_generation_reuses_exact_bytes(tmp_path):
    path = write_class_roster(tmp_path, create_roster("class1", ROWS))
    before = path.read_bytes()
    assert folders.setup_assignment_folder(ROSTER, ASSIGNMENT, workspace_root=tmp_path)
    assert path.read_bytes() == before


@pytest.mark.parametrize("overwrite", [False, True])
def test_direct_paired_writer_disabled_before_any_file(tmp_path, overwrite):
    args = dict(workspace_root=tmp_path, class_id="class1", period="1",
                students=ROWS, school_year="2026-2027", overwrite=overwrite)
    if overwrite:
        write_class_roster(tmp_path, create_roster("class1", ROWS))
    before = snapshot(tmp_path)
    with pytest.raises(class_pair_commit.ClassPairCommitError, match="roster saves are disabled"):
        class_pair_commit.commit_class_pair(**args)
    assert workflows.write_roster_with_class_metadata(**args) is None
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("state", ["fresh", "existing", "other_root"])
def test_legacy_csv_export_cannot_target_canonical_roster(tmp_path, state):
    root = tmp_path / "foreign" if state == "other_root" else tmp_path
    target = root / "classes" / "class1" / "roster.csv"
    if state == "existing":
        write_class_roster(root, create_roster("class1", ROWS))
    before = snapshot(tmp_path)
    assert not workflows.write_roster_csv(str(target), "class1", "1", ROWS)
    assert snapshot(tmp_path) == before
    if state != "existing":
        assert not target.parent.exists()


def test_csv_export_refuses_symlink_and_hardlink_aliases(tmp_path):
    target = write_class_roster(tmp_path, create_roster("class1", ROWS))
    original = target.read_bytes()
    for alias, link in (
        (tmp_path / "symlink.csv", lambda p: p.symlink_to(target)),
        (tmp_path / "hardlink.csv", lambda p: p.hardlink_to(target)),
    ):
        try:
            link(alias)
        except OSError:
            continue  # Native Windows junction/hardlink qualification remains separate.
        assert not workflows.write_roster_csv(str(alias), "class1", "1", ROWS)
        assert target.read_bytes() == original


def test_create_roster_never_calls_injected_writer(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Injected paired writer called.")
    monkeypatch.setattr(roster_workflows, "write_roster_with_class_metadata", unexpected, raising=False)
    monkeypatch.setattr(workflows, "commit_class_pair", unexpected, raising=False)
    assert workflows.prompt_create_roster() == 1
    assert not list(tmp_path.iterdir())
