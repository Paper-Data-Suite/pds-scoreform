"""The installed verifier must enforce the same integrity checks on both platforms."""

from pathlib import PurePosixPath, PureWindowsPath
from unittest.mock import Mock

import pytest

from scripts.verify_issue232_core069_handoff import require_unchanged, snapshot

KEY = "classes/example/modules/scoreform/work/quiz/assignment.json"


@pytest.mark.parametrize("path_type", [PureWindowsPath, PurePosixPath])
@pytest.mark.parametrize("scope", ["/modules/scoreform/", "classes/"])
def test_snapshot_scope_is_portable_and_fails_closed(path_type, scope):
    root, item = Mock(), Mock()
    root.rglob.return_value = [item]
    item.relative_to.return_value = path_type(KEY)
    item.is_file.return_value = True
    item.read_bytes.return_value = b"fictional"
    before = snapshot(root)
    assert set(before) == {KEY}
    require_unchanged(before, before.copy(), scope, "same")
    for changed in ({}, {KEY: "different"}, {**before, KEY + ".extra": "new"}):
        with pytest.raises(RuntimeError, match="content changed"):
            require_unchanged(before, changed, scope, "mutation")
    for empty in ({}, {KEY: None}):
        with pytest.raises(RuntimeError, match="no files matched"):
            require_unchanged(empty, empty, scope, "missing")
