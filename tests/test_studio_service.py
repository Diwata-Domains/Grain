# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio view: packets + PR evidence -> in flight / waiting on you / next / stale."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from grain.services.studio_github import PullRequest
from grain.services.derived_status import Evidence, derive_packet
from grain.services.studio_service import build_view, view_to_dict
from grain.services.studio_service import classify as _classify
from grain.services.studio_workspace import PacketInfo

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def pkt(status: str) -> PacketInfo:
    return PacketInfo("w", "TASK-0001", "t", status, Path("/x"))


def pr(state: str, age_days: int = 1) -> PullRequest:
    t = NOW - timedelta(days=age_days)
    return PullRequest(1, state, "feature/w-x-TASK-0001", "u", t, t)


def classify(packet: PacketInfo, p: PullRequest | None, now=NOW, branch: bool = False):
    ev = Evidence(prs=[p] if p else [], branches=["feature/w-x-TASK-0001"] if branch else [])
    return _classify(derive_packet(packet.task_id, packet.status, "w", None, ev))


def make_workspace(path: Path, packets: dict[str, str]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "grain.toml").write_text(f'[project]\nname = "{path.name}"\n')
    for i, (task_id, status) in enumerate(packets.items(), start=1):
        d = path / "tasks" / f"P1-T{i:02d}-{task_id}"
        d.mkdir(parents=True)
        (d / "task.md").write_text(f"# Task: t{i}\n\n## Metadata\n- **Status:** {status}\n")
    return path


def test_merged_not_done_is_awaiting_approval():
    assert classify(pkt("review"), pr("MERGED"), NOW) == ("waiting_on_you", "awaiting your approval")


def test_done_is_hidden_even_with_open_pr():
    assert classify(pkt("done"), pr("OPEN"), NOW) is None


def test_ready_without_pr_is_next():
    assert classify(pkt("ready"), None, NOW) == ("next", "ready")


def test_open_pr_is_in_review():
    assert classify(pkt("in_progress"), pr("OPEN"), NOW) == ("in_flight", "in review")


def test_in_progress_without_pr_reads_naturally():
    assert classify(pkt("in_progress"), None, NOW) == ("in_flight", "in progress")


def test_needs_fix_without_pr():
    assert classify(pkt("needs_fix"), None, NOW) == ("in_flight", "needs fix")


def test_closed_unmerged_needs_decision():
    assert classify(pkt("in_progress"), pr("CLOSED"), NOW) == ("waiting_on_you", "PR closed, needs a decision")


def test_unknown_and_draft_hidden():
    assert classify(pkt("unknown"), None, NOW) is None
    assert classify(pkt("draft"), None, NOW) is None


def test_build_view_missing_path_and_github_down(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "in_progress"})
    view = build_view([ws, tmp_path / "gone"], NOW, fetch=lambda root: None, git_toplevel=lambda p: tmp_path)
    assert view.missing == [str(tmp_path / "gone")]
    assert [i.task_id for i in view.in_flight] == ["TASK-0001"]
    assert view.github == {str(tmp_path): False}


def test_open_pr_older_than_7_days_is_stale(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "in_progress"})
    old = PullRequest(9, "OPEN", "feature/w-x-TASK-0001", "u", NOW - timedelta(days=8), NOW - timedelta(days=8))
    view = build_view([ws], NOW, fetch=lambda root: [old], git_toplevel=lambda p: tmp_path)
    assert [i.task_id for i in view.stale] == ["TASK-0001"]
    assert [i.pr_number for i in view.in_flight] == [9]


def test_fetch_called_once_per_repo(tmp_path):
    a = make_workspace(tmp_path / "a", {"TASK-0001": "ready"})
    b = make_workspace(tmp_path / "b", {"TASK-0001": "ready"})
    calls = []
    build_view([a, b], NOW, fetch=lambda root: calls.append(root) or [], git_toplevel=lambda p: tmp_path)
    assert calls == [tmp_path]


def test_same_task_id_in_two_workspaces_matches_own_pr(tmp_path):
    a = make_workspace(tmp_path / "apex", {"TASK-0004": "review"})
    b = make_workspace(tmp_path / "assay", {"TASK-0004": "in_progress"})
    prs = [PullRequest(326, "MERGED", "feature/apex-shell-TASK-0004", "u1", NOW, NOW),
           PullRequest(410, "OPEN", "feature/assay-tix-TASK-0004", "u2", NOW, NOW)]
    view = build_view([a, b], NOW, fetch=lambda root: prs, git_toplevel=lambda p: tmp_path)
    assert [(i.workspace, i.pr_number) for i in view.waiting_on_you] == [("apex", 326)]
    assert [(i.workspace, i.pr_number) for i in view.in_flight] == [("assay", 410)]


def test_view_to_dict_is_json_shaped(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "ready"})
    d = view_to_dict(build_view([ws], NOW, fetch=lambda root: None, git_toplevel=lambda p: tmp_path))
    assert set(d) == {"in_flight", "waiting_on_you", "next", "stale", "missing", "github", "unparsed", "ambiguous"}
    assert d["next"][0]["task_id"] == "TASK-0001"


def test_monorepo_root_does_not_claim_sibling_prs(tmp_path):
    root = make_workspace(tmp_path, {"TASK-0019": "review"})
    make_workspace(tmp_path / "apps/sanctum", {})
    prs = [PullRequest(240, "MERGED", "feature/sanctum-x-TASK-0019", "u", NOW, NOW)]
    view = build_view([root, tmp_path / "apps/sanctum"], NOW, fetch=lambda r: prs, git_toplevel=lambda p: tmp_path)
    assert view.waiting_on_you == []
    assert [i.task_id for i in view.in_flight] == ["TASK-0019"]


def test_duplicate_scopes_reported_and_not_linked(tmp_path):
    a = make_workspace(tmp_path / "apps/eden", {"TASK-0003": "in_progress"})
    b = make_workspace(tmp_path / "products/eden", {"TASK-0003": "in_progress"})
    prs = [PullRequest(250, "OPEN", "feature/eden-wire-TASK-0003", "u", NOW, NOW)]
    view = build_view([a, b], NOW, fetch=lambda r: prs, git_toplevel=lambda p: tmp_path)
    assert view.ambiguous == ["eden: apps/eden, products/eden"]
    assert [(i.workspace, i.pr_number) for i in view.in_flight] == [("apps/eden", None), ("products/eden", None)]


def test_unparseable_packets_are_listed_not_dropped(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "ready"})
    d = ws / "tasks" / "P1-T02-TASK-0002"
    d.mkdir()
    (d / "task.md").write_bytes(b"\xff\xfe not utf-8")
    view = build_view([ws], NOW, fetch=lambda r: None, git_toplevel=lambda p: tmp_path)
    assert view.unparsed == ["w TASK-0002"]
    assert [i.task_id for i in view.next] == ["TASK-0001"]


# ── slice 2: placement follows derived status ───────────────────────────────

def test_in_progress_with_merged_pr_waits_on_you():
    assert classify(pkt("in_progress"), pr("MERGED")) == ("waiting_on_you", "awaiting your approval")


def test_ready_with_branch_is_in_flight():
    assert classify(pkt("ready"), None, branch=True) == ("in_flight", "in progress")


def test_draft_with_merged_pr_is_flagged_not_advanced():
    assert classify(pkt("draft"), pr("MERGED")) == ("waiting_on_you", "PR merged, packet still draft")


def test_draft_with_open_pr_is_in_flight():
    assert classify(pkt("draft"), pr("OPEN")) == ("in_flight", "in review, packet still draft")


def test_draft_with_branch_only_stays_hidden():
    assert classify(pkt("draft"), None, branch=True) is None


def test_items_carry_derived_and_recorded_status(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "in_progress"})
    merged = PullRequest(5, "MERGED", "feature/w-x-TASK-0001", "u", NOW, NOW)
    view = build_view([ws], NOW, fetch=lambda r: [merged], git_toplevel=lambda p: tmp_path, branches=lambda r: [])
    item = view.waiting_on_you[0]
    assert (item.status, item.recorded, item.label) == ("review", "in_progress", "awaiting your approval")


def test_branch_evidence_moves_ready_into_flight(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "ready"})
    view = build_view([ws], NOW, fetch=lambda r: [], git_toplevel=lambda p: tmp_path,
                      branches=lambda r: ["feature/w-thing-TASK-0001"])
    assert [(i.task_id, i.label) for i in view.in_flight] == [("TASK-0001", "in progress")]
    assert view.next == []


def test_no_github_ignores_branches(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "ready"})
    view = build_view([ws], NOW, fetch=lambda r: None, git_toplevel=lambda p: tmp_path,
                      branches=lambda r: ["feature/w-thing-TASK-0001"])
    assert [i.task_id for i in view.next] == ["TASK-0001"]


def test_branch_without_commits_for_7_days_is_stale(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "in_progress", "TASK-0002": "in_progress"})
    dates = {"feature/w-a-TASK-0001": NOW - timedelta(days=8), "feature/w-b-TASK-0002": NOW - timedelta(days=2)}
    view = build_view([ws], NOW, fetch=lambda r: [], git_toplevel=lambda p: tmp_path,
                      branches=lambda r: list(dates), commit_dates=lambda r: dates)
    assert [i.task_id for i in view.in_flight] == ["TASK-0001", "TASK-0002"]
    assert [i.task_id for i in view.stale] == ["TASK-0001"]


def test_in_progress_without_branch_is_not_called_stale(tmp_path):
    ws = make_workspace(tmp_path / "w", {"TASK-0001": "in_progress"})
    view = build_view([ws], NOW, fetch=lambda r: [], git_toplevel=lambda p: tmp_path,
                      branches=lambda r: [], commit_dates=lambda r: {})
    assert view.stale == []
