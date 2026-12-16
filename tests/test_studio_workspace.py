# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio reads each workspace's identity (name, scope) and its packets."""

from pathlib import Path

from grain.services.studio_workspace import list_packets, load_workspace


def _mk(path: Path, toml: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "grain.toml").write_text(toml)
    return path


def _packet(ws: Path, name: str, task_md: str) -> None:
    d = ws / "tasks" / name
    d.mkdir(parents=True)
    (d / "task.md").write_text(task_md)


def test_scope_from_toml_then_name(tmp_path):
    ws = _mk(tmp_path / "apps/apex", '[project]\nname = "apex"\n')
    assert load_workspace(ws, git_toplevel=lambda p: tmp_path).scope == "apex"
    ws2 = _mk(tmp_path / "products/assay", '[project]\nname = "assay-kit"\nscope = "assay"\n')
    assert load_workspace(ws2, git_toplevel=lambda p: tmp_path).scope == "assay"


def test_name_falls_back_to_directory(tmp_path):
    ws = _mk(tmp_path / "apps/eden", "")
    got = load_workspace(ws, git_toplevel=lambda p: tmp_path)
    assert (got.name, got.scope) == ("eden", "eden")


def test_repo_root_workspace_has_no_scope(tmp_path):
    ws = _mk(tmp_path, '[project]\nname = "infra"\n')
    assert load_workspace(ws, git_toplevel=lambda p: tmp_path).scope is None


def test_list_packets_reads_status_and_marks_unknown(tmp_path):
    ws = _mk(tmp_path / "w", '[project]\nname = "w"\n')
    _packet(ws, "P1-T01-TASK-0001", "# Task: Ship it\n\n## Metadata\n- **Status:** review\n")
    _packet(ws, "P1-T02-TASK-0002", "# Task: Broken\nno status here\n")
    (ws / "tasks/archive/P0-T01-TASK-0000").mkdir(parents=True)
    got = {p.task_id: (p.title, p.status) for p in list_packets(load_workspace(ws, git_toplevel=lambda p: None))}
    assert got == {"TASK-0001": ("Ship it", "review"), "TASK-0002": ("Broken", "unknown")}


def test_list_packets_honours_tasks_path(tmp_path):
    ws = _mk(tmp_path / "w", '[project]\nname = "w"\n[paths]\ntasks = "work"\n')
    d = ws / "work" / "P1-T01-TASK-0007"
    d.mkdir(parents=True)
    (d / "task.md").write_text("# Task: Elsewhere\n\n## Metadata\n- **Status:** ready\n")
    assert [p.task_id for p in list_packets(load_workspace(ws, git_toplevel=lambda p: None))] == ["TASK-0007"]
