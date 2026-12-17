# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""`grain studio`: show, scan, add, remove."""

import json
from pathlib import Path

from click.testing import CliRunner

from grain.cli import main
from grain.services.studio_registry import load_registry, save_registry


def make_workspace(path: Path, packets: dict[str, str]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "grain.toml").write_text(f'[project]\nname = "{path.name}"\n')
    for i, (task_id, status) in enumerate(packets.items(), start=1):
        d = path / "tasks" / f"P1-T{i:02d}-{task_id}"
        d.mkdir(parents=True)
        (d / "task.md").write_text(f"# Task: t{i}\n\n## Metadata\n- **Status:** {status}\n")
    return path


def test_studio_json_uses_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_STUDIO_CONFIG", str(tmp_path / "s.toml"))
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "ready"})
    save_registry(tmp_path / "s.toml", [ws])
    monkeypatch.setattr("grain.services.studio_github.cached_prs", lambda root, now=None: None)
    out = CliRunner().invoke(main, ["--format", "json", "studio"])
    assert out.exit_code == 0, out.output
    assert json.loads(out.output)["next"][0]["task_id"] == "TASK-0001"


def test_studio_text_sections_and_github_note(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_STUDIO_CONFIG", str(tmp_path / "s.toml"))
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "in_progress"})
    save_registry(tmp_path / "s.toml", [ws, tmp_path / "gone"])
    monkeypatch.setattr("grain.services.studio_github.cached_prs", lambda root, now=None: None)
    out = CliRunner().invoke(main, ["studio"])
    assert out.exit_code == 0, out.output
    for heading in ("In flight", "Waiting on you", "Next", "Stale"):
        assert heading in out.output
    assert "TASK-0001" in out.output and "missing:" in out.output


def test_studio_empty_registry_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_STUDIO_CONFIG", str(tmp_path / "s.toml"))
    out = CliRunner().invoke(main, ["studio"])
    assert out.exit_code == 0
    assert "grain studio scan" in out.output


def test_studio_scan_adds_workspaces(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_STUDIO_CONFIG", str(tmp_path / "s.toml"))
    make_workspace(tmp_path / "root/a", {})
    out = CliRunner().invoke(main, ["studio", "scan", str(tmp_path / "root")])
    assert out.exit_code == 0, out.output
    assert load_registry(tmp_path / "s.toml") == [tmp_path / "root/a"]


def test_studio_add_and_remove(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_STUDIO_CONFIG", str(tmp_path / "s.toml"))
    ws = make_workspace(tmp_path / "w", {})
    CliRunner().invoke(main, ["studio", "add", str(ws)])
    assert load_registry(tmp_path / "s.toml") == [ws.resolve()]
    CliRunner().invoke(main, ["studio", "remove", str(ws)])
    assert load_registry(tmp_path / "s.toml") == []


def test_studio_text_shows_recorded_status_when_derived_differs(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from grain.services.studio_github import PullRequest

    monkeypatch.setenv("GRAIN_STUDIO_CONFIG", str(tmp_path / "s.toml"))
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "in_progress"})
    save_registry(tmp_path / "s.toml", [ws])
    t = datetime(2026, 12, 15, tzinfo=timezone.utc)
    merged = PullRequest(3, "MERGED", "feature/w-x-TASK-0001", "https://pr/3", t, t)
    monkeypatch.setattr("grain.services.studio_workspace._git_toplevel", lambda p: tmp_path)
    monkeypatch.setattr("grain.services.studio_github.cached_prs", lambda root, now=None: [merged])
    monkeypatch.setattr("grain.services.studio_github.list_branches", lambda root: [])
    out = CliRunner().invoke(main, ["studio"])
    assert out.exit_code == 0, out.output
    assert "Waiting on you (1)" in out.output
    assert "w  TASK-0001  awaiting your approval  (task.md: in_progress)  t1  https://pr/3" in out.output
