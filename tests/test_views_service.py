# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Generated views: current_task.md and backlog status fields from derived status."""

from datetime import datetime, timezone
from pathlib import Path

from click.testing import CliRunner

from grain.cli import main
from grain.services.derived_status import Derived, Evidence
from grain.services.reconcile_service import reconcile
from grain.services.studio_github import PullRequest
from grain.services.views_service import BACKLOG_NOTE, CURRENT_TASK_HEADER, sync_views

T = datetime(2026, 12, 15, tzinfo=timezone.utc)

BACKLOG = """# Backlog

## Phase 1 — Start

### P1-T01 — One
- **Status:** in_progress
- **Description:** keep me

### P1-T02 — Two
- **Status:** ready

### P1-T03 — Three
- **Status:** draft
"""


def workspace(tmp_path: Path, statuses: dict[str, str], opted_in: bool = True) -> Path:
    root = tmp_path / "w"
    (root / "docs" / "working").mkdir(parents=True)
    (root / "docs" / "working" / "backlog.md").write_text(BACKLOG)
    (root / "docs" / "working" / "current_focus.md").write_text("# Focus\n\nfounder words\n")
    (root / "docs" / "working" / "current_task.md").write_text("# Current Task\n\nTask ID: none\nTask Path: none\nStatus: idle\n")
    toml = '[project]\nname = "w"\n'
    if opted_in:
        toml += "\n[status]\nderived = true\n"
    (root / "grain.toml").write_text(toml)
    for i, (tid, status) in enumerate(statuses.items(), 1):
        d = root / "tasks" / f"P1-T{i:02d}-{tid}"
        d.mkdir(parents=True)
        (d / "task.md").write_text(f"# Task: t{i}\n\n## Metadata\n- **ID:** {tid}\n- **Status:** {status}\n")
    return root


def derived(root: Path, rows: list[tuple[str, str, str, str]]) -> list[Derived]:
    dirs = {p.name.split("-", 2)[2]: p for p in (root / "tasks").iterdir()}
    return [Derived(tid, status, recorded, lbl, None, None, dirs[tid]) for tid, status, recorded, lbl in rows]


def test_backlog_status_fields_follow_derived(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "in_progress", "TASK-0002": "ready", "TASK-0003": "draft"})
    rows = [("TASK-0001", "review", "in_progress", "awaiting your approval"),
            ("TASK-0002", "in_progress", "ready", "in progress"),
            ("TASK-0003", "draft", "draft", "draft")]
    result = sync_views(root, derived=derived(root, rows))
    text = (root / "docs/working/backlog.md").read_text()
    assert "### P1-T01 — One\n- **Status:** review\n- **Description:** keep me" in text
    assert "### P1-T02 — Two\n- **Status:** in_progress" in text
    assert "### P1-T03 — Three\n- **Status:** draft" in text
    assert text.count(BACKLOG_NOTE) == 1 and text.startswith("# Backlog\n\n" + BACKLOG_NOTE)
    assert "docs/working/backlog.md" in result.files_updated


def test_backlog_note_inserted_once(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "ready"})
    rows = [("TASK-0001", "ready", "ready", "ready")]
    sync_views(root, derived=derived(root, rows))
    second = sync_views(root, derived=derived(root, rows))
    assert (root / "docs/working/backlog.md").read_text().count(BACKLOG_NOTE) == 1
    assert second.files_updated == []


def test_current_task_points_at_newest_in_progress(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "in_progress", "TASK-0002": "ready", "TASK-0003": "review"})
    rows = [("TASK-0001", "in_progress", "in_progress", "in progress"),
            ("TASK-0002", "in_progress", "ready", "in progress"),
            ("TASK-0003", "review", "review", "in review")]
    sync_views(root, derived=derived(root, rows))
    text = (root / "docs/working/current_task.md").read_text()
    assert text.startswith(CURRENT_TASK_HEADER)
    assert "Task ID: TASK-0002\nTask Path: tasks/P1-T02-TASK-0002/\nStatus: in_progress\n" in text
    assert "- TASK-0001 (in progress)" in text and "- TASK-0003 (in review)" in text


def test_current_task_idle_when_nothing_in_flight(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "done", "TASK-0002": "draft"})
    rows = [("TASK-0001", "done", "done", "done"), ("TASK-0002", "draft", "draft", "draft")]
    sync_views(root, derived=derived(root, rows))
    text = (root / "docs/working/current_task.md").read_text()
    assert "Task ID: none\nTask Path: none\nStatus: idle\n" in text
    assert "TASK-0002" not in text


def test_never_writes_task_md_or_focus(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"})
    before = {p: p.read_bytes() for p in root.rglob("task.md")}
    focus = (root / "docs/working/current_focus.md").read_bytes()
    sync_views(root, derived=derived(root, [("TASK-0001", "review", "in_progress", "in review")]))
    assert {p: p.read_bytes() for p in root.rglob("task.md")} == before
    assert (root / "docs/working/current_focus.md").read_bytes() == focus


def test_dry_run_writes_nothing(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"})
    before = (root / "docs/working/backlog.md").read_text()
    result = sync_views(root, derived=derived(root, [("TASK-0001", "review", "in_progress", "in review")]), dry_run=True)
    assert (root / "docs/working/backlog.md").read_text() == before
    assert "docs/working/backlog.md" in result.files_updated


def test_not_opted_in_refuses(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"}, opted_in=False)
    result = sync_views(root, derived=[])
    assert not result.ok and "[status] derived = true" in result.errors[0]


def test_cli_task_views(tmp_path, monkeypatch):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"})
    (root / "docs" / "runtime").mkdir(parents=True)
    (root / "docs" / "runtime" / "PROJECT_RULES.md").write_text("rules")
    merged = PullRequest(4, "MERGED", "feature/w-x-TASK-0001", "u", T, T, "feat(w): x [TASK-0001]")
    monkeypatch.setattr("grain.services.derived_status.gather_evidence", lambda repo_root, refresh=False: Evidence([merged], []))
    monkeypatch.setattr("grain.services.derived_status.repo_scopes", lambda repo_root: ["w"])
    monkeypatch.setattr("grain.services.studio_workspace._git_toplevel", lambda p: tmp_path)
    out = CliRunner().invoke(main, ["--repo", str(root), "task", "views"])
    assert out.exit_code == 0, out.output
    assert "TASK-0001  in_progress -> review  (awaiting your approval)" in out.output
    assert "- **Status:** review" in (root / "docs/working/backlog.md").read_text()


def test_reconcile_accepts_derived_backlog_status(tmp_path, monkeypatch):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"})
    merged = PullRequest(4, "MERGED", "feature/w-x-TASK-0001", "u", T, T, "feat(w): x [TASK-0001]")
    monkeypatch.setattr("grain.services.derived_status.gather_evidence", lambda repo_root, refresh=False: Evidence([merged], []))
    monkeypatch.setattr("grain.services.derived_status.repo_scopes", lambda repo_root: ["w"])
    monkeypatch.setattr("grain.services.studio_workspace._git_toplevel", lambda p: tmp_path)
    sync_views(root)
    result = reconcile(root)
    assert not [i for i in result.issues if i.check == "packet_backlog_mismatch"]


def test_reconcile_still_flags_real_drift_when_opted_in(tmp_path, monkeypatch):
    root = workspace(tmp_path, {"TASK-0001": "ready"})
    monkeypatch.setattr("grain.services.derived_status.gather_evidence", lambda repo_root, refresh=False: Evidence([], []))
    monkeypatch.setattr("grain.services.derived_status.repo_scopes", lambda repo_root: ["w"])
    monkeypatch.setattr("grain.services.studio_workspace._git_toplevel", lambda p: tmp_path)
    result = reconcile(root)  # backlog says in_progress, packet and evidence say ready
    assert [i for i in result.issues if i.check == "packet_backlog_mismatch"]


# ── review fixes ─────────────────────────────────────────────────────────────

def _patch_evidence(monkeypatch, tmp_path, evidence):
    monkeypatch.setattr("grain.services.derived_status.gather_evidence", lambda repo_root, refresh=False: evidence)
    monkeypatch.setattr("grain.services.derived_status.repo_scopes", lambda repo_root: ["w"])
    monkeypatch.setattr("grain.services.studio_workspace._git_toplevel", lambda p: tmp_path)


def _workflow_ws(tmp_path, status):
    root = workspace(tmp_path, {"TASK-0001": status})
    (root / "docs/working/backlog.md").write_text(
        "# Backlog\n\n## Phase 1 — Start\n\n### P1-T01 — One\n- **Status:** " + status + "\n"
    )
    (root / "docs/working/current_focus.md").write_text("# Current Focus\n\n## Current Phase\nPhase 1 — Start\n")
    (root / "docs/working/current_task.md").write_text(
        f"# Current Task\n\nTask ID: TASK-0001\nTask Path: tasks/P1-T01-TASK-0001/\nStatus: {status}\n"
    )
    return root


import pytest  # noqa: E402


@pytest.mark.parametrize("recorded,evidence", [
    ("in_progress", Evidence([PullRequest(4, "OPEN", "feature/w-x-TASK-0001", "u", T, T)], [])),
    ("ready", Evidence([], ["feature/w-x-TASK-0001"])),
    ("in_progress", Evidence([PullRequest(4, "MERGED", "feature/w-x-TASK-0001", "u", T, T)], [])),
])
def test_workflow_next_accepts_generated_views(tmp_path, monkeypatch, recorded, evidence):
    from grain.services.workflow_service import evaluate_workflow_state

    root = _workflow_ws(tmp_path, recorded)
    _patch_evidence(monkeypatch, tmp_path, evidence)
    assert sync_views(root).ok
    _, evaluation = evaluate_workflow_state(root)
    assert evaluation.stop_reason != "workflow_state_drift", evaluation.blocking_reasons


def test_awaiting_approval_is_still_the_current_task(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"})
    sync_views(root, derived=derived(root, [("TASK-0001", "review", "in_progress", "awaiting your approval")]))
    assert "Task ID: TASK-0001\n" in (root / "docs/working/current_task.md").read_text()


def test_needs_fix_outranks_in_progress(tmp_path):
    root = workspace(tmp_path, {"TASK-0001": "needs_fix", "TASK-0002": "in_progress"})
    rows = [("TASK-0001", "needs_fix", "needs_fix", "needs fix"), ("TASK-0002", "in_progress", "in_progress", "in progress")]
    sync_views(root, derived=derived(root, rows))
    assert "Task ID: TASK-0001\n" in (root / "docs/working/current_task.md").read_text()


def test_views_refuse_without_evidence(tmp_path, monkeypatch):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"})
    _patch_evidence(monkeypatch, tmp_path, Evidence(prs=None, branches=[]))
    before = (root / "docs/working/backlog.md").read_text()
    result = sync_views(root)
    assert not result.ok and "no PR evidence" in result.errors[0]
    assert (root / "docs/working/backlog.md").read_text() == before


def test_views_refuse_when_scope_is_shared(tmp_path, monkeypatch):
    root = workspace(tmp_path, {"TASK-0001": "in_progress"})
    _patch_evidence(monkeypatch, tmp_path, Evidence([PullRequest(4, "OPEN", "feature/w-x-TASK-0001", "u", T, T)], []))
    monkeypatch.setattr("grain.services.derived_status.repo_scopes", lambda repo_root: ["w", "w"])
    assert not sync_views(root).ok


def test_views_refresh_bypasses_cache(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("grain.services.derived_status.gather_evidence",
                        lambda repo_root, refresh=False: seen.append(refresh) or Evidence([], []))
    monkeypatch.setattr("grain.services.derived_status.repo_scopes", lambda repo_root: ["w"])
    monkeypatch.setattr("grain.services.studio_workspace._git_toplevel", lambda p: tmp_path)
    root = workspace(tmp_path, {"TASK-0001": "ready"})
    sync_views(root, refresh=True)
    assert seen == [True]


def test_backlog_note_when_title_has_no_newline():
    from grain.services.views_service import render_backlog

    assert render_backlog("# Backlog", []) == "# Backlog\n\n" + BACKLOG_NOTE + "\n"


def test_non_utf8_grain_toml_is_not_opted_in(tmp_path):
    from grain.services.derived_status import is_opted_in

    (tmp_path / "grain.toml").write_bytes(b"\xff\xfe")
    assert is_opted_in(tmp_path) is False
