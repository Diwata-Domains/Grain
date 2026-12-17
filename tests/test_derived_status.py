# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Derived status: evidence gathering, PR cache, token fallback, opt-in."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from grain.services import studio_github
from grain.services.derived_status import (
    Evidence,
    derive_packet,
    derive_workspace,
    is_opted_in,
    repo_siblings,
)
from grain.services.studio_github import (
    PullRequest,
    branch_owner,
    cached_prs,
    fetch_prs_token,
    list_branches,
    match_branch,
)

NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
T = NOW - timedelta(days=1)
SIBS = frozenset({"sanctum", "assay"})


def pr(number, state, branch, title=""):
    return PullRequest(number, state, branch, f"u/{number}", T, T, title)


# ── matching ─────────────────────────────────────────────────────────────────

def test_branch_owner_longest_sibling_prefix():
    assert branch_owner("feature/sanctum-x-TASK-0043", SIBS) == "sanctum"
    assert branch_owner("feature/other-x-TASK-0043", SIBS) is None


def test_sibling_branch_does_not_advance_root_packet():
    ev = Evidence(prs=[], branches=["feature/sanctum-rail-TASK-0043"])
    assert derive_packet("TASK-0043", "ready", None, SIBS, ev).status == "ready"
    assert derive_packet("TASK-0043", "ready", "sanctum", SIBS, ev).status == "in_progress"


def test_sibling_pr_does_not_advance_root_packet():
    merged = pr(265, "MERGED", "feature/sanctum-rail-TASK-0043", "feat(sanctum): rails [TASK-0043]")
    ev = Evidence(prs=[merged], branches=[])
    root = derive_packet("TASK-0043", "in_progress", None, SIBS, ev)
    assert (root.status, root.pr) == ("in_progress", None)
    owned = derive_packet("TASK-0043", "in_progress", "sanctum", SIBS, ev)
    assert (owned.status, owned.label, owned.pr.number) == ("review", "awaiting your approval", 265)


def test_match_branch_without_siblings_uses_scope_prefix():
    assert match_branch(["feature/assay-x-TASK-0087"], "TASK-0087", "assay") == "feature/assay-x-TASK-0087"
    assert match_branch(["feature/assay-x-TASK-00871"], "TASK-0087", "assay") is None


def test_reopened_work_prefers_open_pr():
    ev = Evidence(prs=[pr(1, "MERGED", "feature/assay-a-TASK-0001"), pr(2, "OPEN", "feature/assay-b-TASK-0001")], branches=[])
    d = derive_packet("TASK-0001", "in_progress", "assay", SIBS, ev)
    assert (d.status, d.label, d.pr.number) == ("review", "in review", 2)


def test_no_github_falls_back_to_recorded():
    d = derive_packet("TASK-0001", "in_progress", "assay", SIBS, Evidence(prs=None, branches=["feature/assay-TASK-0001"]))
    assert (d.status, d.label, d.pr) == ("in_progress", "in progress", None)
    assert derive_packet("TASK-0001", "ready", "assay", SIBS, None).status == "ready"


# ── branches ─────────────────────────────────────────────────────────────────

def test_list_branches_strips_remote_and_dedups(tmp_path):
    out = "refs/heads/main\nrefs/heads/feature/a\nrefs/remotes/origin/feature/a\nrefs/remotes/origin/HEAD\nrefs/remotes/origin/fix/b\n"
    assert list_branches(tmp_path, run=lambda a, c: (0, out)) == ["feature/a", "fix/b", "main"]


def test_list_branches_failure_is_empty(tmp_path):
    def boom(a, c):
        raise FileNotFoundError
    assert list_branches(tmp_path, run=boom) == []
    assert list_branches(tmp_path, run=lambda a, c: (128, "")) == []


# ── token fallback ───────────────────────────────────────────────────────────

ROW = {"number": 7, "state": "closed", "merged_at": "2026-12-15T00:00:00Z", "head": {"ref": "feature/assay-x-TASK-0001"},
       "html_url": "u", "updated_at": "2026-12-15T00:00:00Z", "created_at": "2026-12-14T00:00:00Z", "title": "t"}


def test_token_fetch_maps_states(tmp_path):
    rows = [ROW, {**ROW, "number": 8, "merged_at": None}, {**ROW, "number": 9, "state": "open", "merged_at": None}]
    seen = []
    def get(url, headers):
        seen.append((url, headers["Authorization"]))
        return 200, json.dumps(rows)
    prs = fetch_prs_token(tmp_path, "tok", http_get=get, remote=lambda p: "git@github.com:Org/Repo.git")
    assert [(p.number, p.state) for p in prs] == [(7, "MERGED"), (8, "CLOSED"), (9, "OPEN")]
    assert seen[0] == ("https://api.github.com/repos/Org/Repo/pulls?state=all&per_page=100&page=1", "Bearer tok")


def test_token_fetch_paginates(tmp_path):
    pages = {1: [ROW] * 100, 2: [ROW]}
    def get(url, headers):
        return 200, json.dumps(pages[int(url.rsplit("=", 1)[1])])
    prs = fetch_prs_token(tmp_path, "t", http_get=get, remote=lambda p: "https://github.com/o/r")
    assert len(prs) == 101


def test_token_fetch_failures_are_none(tmp_path):
    assert fetch_prs_token(tmp_path, "t", http_get=lambda u, h: (401, ""), remote=lambda p: "https://github.com/o/r") is None
    assert fetch_prs_token(tmp_path, "t", http_get=lambda u, h: (200, "x"), remote=lambda p: "https://github.com/o/r") is None
    assert fetch_prs_token(tmp_path, "t", remote=lambda p: "https://gitlab.com/o/r") is None


def test_fetch_any_uses_token_when_gh_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(studio_github, "fetch_prs", lambda root: None)
    monkeypatch.setattr(studio_github, "fetch_prs_token", lambda root, token: [pr(1, "OPEN", "b")] if token == "tok" else None)
    monkeypatch.delenv("GRAIN_GITHUB_TOKEN", raising=False)
    assert studio_github.fetch_prs_any(tmp_path) is None
    monkeypatch.setenv("GRAIN_GITHUB_TOKEN", "tok")
    assert studio_github.fetch_prs_any(tmp_path)[0].number == 1


# ── cache ────────────────────────────────────────────────────────────────────

def test_cache_reuses_within_ttl_and_refetches_after(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_CACHE_DIR", str(tmp_path / "c"))
    calls = []
    def fetch(root):
        calls.append(root)
        return [pr(len(calls), "OPEN", "feature/x-TASK-0001", "t")]
    first = cached_prs(tmp_path, now=NOW, ttl=120, fetch=fetch)
    again = cached_prs(tmp_path, now=NOW + timedelta(seconds=60), ttl=120, fetch=fetch)
    assert len(calls) == 1 and again == first
    later = cached_prs(tmp_path, now=NOW + timedelta(seconds=121), ttl=120, fetch=fetch)
    assert len(calls) == 2 and later[0].number == 2


def test_cache_never_stores_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_CACHE_DIR", str(tmp_path / "c"))
    assert cached_prs(tmp_path, now=NOW, ttl=120, fetch=lambda r: None) is None
    assert cached_prs(tmp_path, now=NOW, ttl=120, fetch=lambda r: [pr(3, "OPEN", "b")])[0].number == 3


def test_corrupt_cache_refetches(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_CACHE_DIR", str(tmp_path / "c"))
    cached_prs(tmp_path, now=NOW, ttl=120, fetch=lambda r: [pr(1, "OPEN", "b")])
    for f in (tmp_path / "c" / "prs").iterdir():
        f.write_text("{oops")
    assert cached_prs(tmp_path, now=NOW, ttl=120, fetch=lambda r: [pr(2, "OPEN", "b")])[0].number == 2


# ── opt-in and workspace ─────────────────────────────────────────────────────

def test_opt_in(tmp_path):
    assert is_opted_in(tmp_path) is False
    (tmp_path / "grain.toml").write_text("[status]\nderived = true\n")
    assert is_opted_in(tmp_path) is True
    (tmp_path / "grain.toml").write_text('[status]\nderived = "yes"\n')
    assert is_opted_in(tmp_path) is False
    (tmp_path / "grain.toml").write_text("not toml [")
    assert is_opted_in(tmp_path) is False


def _ws(path: Path, name: str, packets: dict[str, str]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "grain.toml").write_text(f'[project]\nname = "{name}"\n')
    for i, (tid, status) in enumerate(packets.items(), 1):
        d = path / "tasks" / f"P1-T{i:02d}-{tid}"
        d.mkdir(parents=True)
        (d / "task.md").write_text(f"# Task: t\n\n## Metadata\n- **Status:** {status}\n")
    return path


def test_repo_siblings_scans_workspaces(tmp_path):
    _ws(tmp_path / "products" / "assay", "assay", {})
    _ws(tmp_path / "apps" / "sanctum", "sanctum", {})
    (tmp_path / "grain.toml").write_text('[project]\nname = "root"\n')
    assert repo_siblings(tmp_path) == frozenset({"assay", "sanctum"})


def test_derive_workspace(tmp_path):
    ws = _ws(tmp_path / "products" / "assay", "assay", {"TASK-0001": "in_progress", "TASK-0002": "ready", "TASK-0003": "done"})
    ev = Evidence(prs=[pr(9, "MERGED", "feature/assay-a-TASK-0001")], branches=["feature/assay-b-TASK-0002"])
    out = {d.task_id: (d.status, d.label) for d in derive_workspace(ws, evidence=ev, git_toplevel=lambda p: tmp_path)}
    assert out == {
        "TASK-0001": ("review", "awaiting your approval"),
        "TASK-0002": ("in_progress", "in progress"),
        "TASK-0003": ("done", "done"),
    }


def test_derive_workspace_outside_git_is_recorded(tmp_path):
    ws = _ws(tmp_path / "w", "w", {"TASK-0001": "ready"})
    out = derive_workspace(ws, git_toplevel=lambda p: None)
    assert [(d.status, d.pr) for d in out] == [("ready", None)]


def test_branch_last_commit_keeps_newest(tmp_path):
    from grain.services.studio_github import branch_last_commit

    out = ("refs/heads/feature/a 2026-12-01T10:00:00+00:00\n"
           "refs/remotes/origin/feature/a 2026-12-05T10:00:00+00:00\n"
           "refs/remotes/origin/HEAD 2026-12-05T10:00:00+00:00\n"
           "refs/heads/bad not-a-date\n")
    got = branch_last_commit(tmp_path, run=lambda a, c: (0, out))
    assert got == {"feature/a": datetime(2026, 12, 5, 10, tzinfo=timezone.utc)}
    assert branch_last_commit(tmp_path, run=lambda a, c: (1, "")) == {}


def test_malformed_cache_rows_refetch(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_CACHE_DIR", str(tmp_path / "c"))
    cached_prs(tmp_path, now=NOW, ttl=120, fetch=lambda r: [pr(1, "OPEN", "b")])
    (f,) = (tmp_path / "c" / "prs").glob("*.json")
    f.write_text('{"fetched_at": 123, "prs": []}')
    assert cached_prs(tmp_path, now=NOW, ttl=120, fetch=lambda r: [pr(2, "OPEN", "b")])[0].number == 2
    f.write_text(json.dumps({"fetched_at": NOW.isoformat(), "prs": [{"number": 1, "updated_at": None}]}))
    assert cached_prs(tmp_path, now=NOW, ttl=120, fetch=lambda r: [pr(3, "OPEN", "b")])[0].number == 3
    assert oct(f.stat().st_mode & 0o777) == "0o600"


def test_token_fetch_null_timestamps_is_none(tmp_path):
    rows = [{**ROW, "updated_at": None}]
    assert fetch_prs_token(tmp_path, "t", http_get=lambda u, h: (200, json.dumps(rows)),
                           remote=lambda p: "https://github.com/o/r") is None


def test_derive_workspace_shared_scope_keeps_recorded(tmp_path, monkeypatch):
    import grain.services.derived_status as ds

    ws = _ws(tmp_path / "apps" / "eden", "eden", {"TASK-0003": "in_progress"})
    monkeypatch.setattr(ds, "repo_scopes", lambda r: ["eden", "eden"])
    monkeypatch.setattr(ds, "gather_evidence", lambda r, refresh=False: Evidence([pr(1, "OPEN", "feature/eden-x-TASK-0003")], []))
    (d,) = derive_workspace(ws, git_toplevel=lambda p: tmp_path)
    assert (d.status, d.has_evidence) == ("in_progress", False)
