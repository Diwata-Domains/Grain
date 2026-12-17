# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio view: one read-only picture of every registered workspace.

``classify`` is the single place the section rules live. Placement follows the
*derived* status (recorded status + branch/PR evidence, through the packet reducer
in ``domain/packet_evidence.py``). Status vocabulary is unchanged: "awaiting your
approval" is a label (merged PR, packet in review), never a packet status.
Nothing here writes to a workspace.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from grain.services import studio_github, studio_workspace
from grain.services.derived_status import Derived, Evidence, derive_packet
from grain.services.studio_github import PullRequest
from grain.services.studio_workspace import PacketInfo, list_packets, load_workspace

STALE_AFTER = timedelta(days=7)


@dataclass(frozen=True)
class StudioItem:
    workspace: str
    task_id: str
    title: str
    status: str      # derived status (equals recorded when there is no evidence or no GitHub)
    label: str
    pr_url: str | None
    pr_number: int | None
    recorded: str = ""  # status as written in task.md


@dataclass(frozen=True)
class StudioView:
    in_flight: list[StudioItem]
    waiting_on_you: list[StudioItem]
    next: list[StudioItem]
    stale: list[StudioItem]
    missing: list[str]
    github: dict[str, bool]
    unparsed: list[str]      # "<workspace> <TASK-####>" whose task.md has no readable status
    ambiguous: list[str]     # "<scope>: <path>, <path>" when two workspaces in one repo share a scope


def classify(d: Derived) -> tuple[str, str] | None:
    """Place a packet by its derived status (labels come from the packet reducer)."""
    if d.status == "done":
        return None
    pr_state = d.pr.state if d.pr else None
    if pr_state in ("MERGED", "CLOSED") or d.label == "awaiting your approval":
        return ("waiting_on_you", d.label)
    if pr_state == "OPEN" or d.status in ("in_progress", "review", "needs_fix"):
        return ("in_flight", d.label)
    if d.status == "ready":
        return ("next", d.label)
    return None


def _is_stale(pr: PullRequest | None, now: datetime, last_commit: datetime | None = None) -> bool:
    """An open PR older than 7 days, or in progress (branch, no PR) with no commit in 7 days."""
    if pr is None:
        return last_commit is not None and now - last_commit > STALE_AFTER
    if pr.state != "OPEN":
        return False
    return now - pr.created_at > STALE_AFTER or now - pr.updated_at > STALE_AFTER


def build_view(
    paths: list[Path], now: datetime, fetch=None, git_toplevel=None, branches=None, commit_dates=None
) -> StudioView:
    # None means "the module-level default, resolved at call time" so callers and tests can patch it.
    fetch = fetch or (lambda root: studio_github.cached_prs(root, now=now))
    branches = branches or studio_github.list_branches
    commit_dates = commit_dates or studio_github.branch_last_commit
    git_toplevel = git_toplevel or studio_workspace._git_toplevel
    sections: dict[str, list[StudioItem]] = {"in_flight": [], "waiting_on_you": [], "next": [], "stale": []}
    missing: list[str] = []
    unparsed: list[str] = []
    ambiguous: list[str] = []
    pr_cache: dict[str, list[PullRequest] | None] = {}
    branch_cache: dict[str, list[str]] = {}
    date_cache: dict[str, dict[str, datetime]] = {}

    workspaces = []
    for path in paths:
        if not Path(path).is_dir():
            missing.append(str(path))
            continue
        workspaces.append(load_workspace(Path(path), git_toplevel=git_toplevel))

    # Sibling scopes per repo: a PR belongs to exactly one workspace in its repo.
    by_repo: dict[str, list] = {}
    for ws in workspaces:
        if ws.repo_root is not None:
            by_repo.setdefault(str(ws.repo_root), []).append(ws)
    siblings: dict[str, frozenset[str]] = {}
    duplicated: set[tuple[str, str]] = set()
    for repo, group in by_repo.items():
        scopes = [w.scope for w in group if w.scope is not None]
        siblings[repo] = frozenset(scopes)
        for scope in sorted({s for s in scopes if scopes.count(s) > 1}):
            rels = sorted(str(w.path.relative_to(w.repo_root)) for w in group if w.scope == scope)
            ambiguous.append(f"{scope}: {', '.join(rels)}")
            duplicated.add((repo, scope))

    for ws in workspaces:
        prs: list[PullRequest] | None = None
        repo = str(ws.repo_root) if ws.repo_root is not None else None
        if repo is not None:
            if repo not in pr_cache:
                pr_cache[repo] = fetch(ws.repo_root)
            prs = pr_cache[repo]
            if repo not in branch_cache:
                branch_cache[repo] = branches(ws.repo_root) if prs is not None else []
                date_cache[repo] = commit_dates(ws.repo_root) if prs is not None else {}
        is_dup = repo is not None and (repo, ws.scope) in duplicated
        display = str(ws.path.relative_to(ws.repo_root)) if is_dup else ws.name
        for packet in list_packets(ws):
            if packet.status == "unknown":
                unparsed.append(f"{display} {packet.task_id}")
                continue
            evidence = None
            if prs is not None and not is_dup:
                evidence = Evidence(prs=prs, branches=branch_cache.get(repo, []))
            d = derive_packet(packet.task_id, packet.status, ws.scope, siblings.get(repo, frozenset()), evidence)
            placed = classify(d)
            if placed is None:
                continue
            section, label = placed
            pr = d.pr
            item = StudioItem(
                workspace=display, task_id=packet.task_id, title=packet.title,
                status=d.status, label=label,
                pr_url=pr.url if pr else None, pr_number=pr.number if pr else None,
                recorded=packet.status,
            )
            sections[section].append(item)
            last_commit = date_cache.get(repo, {}).get(d.branch) if d.branch else None
            if section == "in_flight" and _is_stale(pr, now, last_commit):
                sections["stale"].append(item)

    order = lambda i: (i.workspace, i.task_id)  # noqa: E731
    return StudioView(
        in_flight=sorted(sections["in_flight"], key=order),
        waiting_on_you=sorted(sections["waiting_on_you"], key=order),
        next=sorted(sections["next"], key=order),
        stale=sorted(sections["stale"], key=order),
        missing=missing,
        github={k: v is not None for k, v in pr_cache.items()},
        unparsed=sorted(unparsed),
        ambiguous=ambiguous,
    )


def view_to_dict(view: StudioView) -> dict:
    return asdict(view)
