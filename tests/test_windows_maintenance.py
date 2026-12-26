"""Maintenance updates only operate on a matching, unlinked app bundle."""
from pathlib import Path

import pytest

from scripts.windows_maintenance import EXE, check_inventory, inventory, plan, render_script, safe_name


@pytest.mark.parametrize("name", [
    "../settings.json", "_internal/x/../../other", "C:/outside/file", "/absolute", "other.exe",
    "_internal/anything*", "_internal/a:stream", "_internal/quoted\"", "_internal/{app}",
    "_internal/folder./ambiguous", "_internal/blank ", "unins000.exe", "_internal/line\nbreak",
])
def test_non_bundle_or_ambiguous_names_are_rejected(name):
    with pytest.raises(ValueError):
        safe_name(name)


def test_only_replaced_runtime_files_are_packaged_and_verified(tmp_path):
    runtime = tmp_path / "_internal"
    runtime.mkdir()
    (tmp_path / EXE).write_bytes(b"old")
    (tmp_path / "unins000.exe").write_bytes(b"uninstaller")
    (runtime / "common.dll").write_bytes(b"shared")
    (runtime / "retired.dll").write_bytes(b"old library")
    before = inventory(tmp_path)
    (runtime / "retired.dll").unlink()
    (tmp_path / EXE).write_bytes(b"current")
    (runtime / "replacement.dll").write_bytes(b"new library")
    after = inventory(tmp_path)
    assert plan(before, after) == ([EXE, "_internal/replacement.dll"], ["_internal/retired.dll"])
    script = render_script(tmp_path, {"files": before}, {"files": after, "version": "4.1.0"}, Path("out"))
    assert "unins000" not in script and "common.dll" not in script
    assert "filesandordirs" not in script
    assert "replacement.dll" in script and "retired.dll" in script
    assert before[EXE]["sha256"] in script
    check_inventory(inventory(tmp_path), after)
    with pytest.raises(ValueError, match="mismatch"):
        check_inventory(inventory(tmp_path), before)
    with pytest.raises(ValueError, match="distinct"):
        plan(after, after)
    (runtime / "common.dll").write_bytes(b"unexpected change")
    with pytest.raises(ValueError, match="1 different"):
        check_inventory(inventory(tmp_path), after)


def test_maintenance_inventory_will_not_follow_links(tmp_path):
    runtime = tmp_path / "_internal"
    runtime.mkdir()
    (tmp_path / EXE).write_bytes(b"app")
    external = tmp_path / "outside"
    external.mkdir()
    try:
        (runtime / "junction").symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symlinks requires Windows developer mode")
    with pytest.raises(ValueError, match="linked"):
        inventory(tmp_path)
