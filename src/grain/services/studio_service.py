# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio view: one read-only picture of every registered workspace.

``classify`` is the single place the section rules live. Status vocabulary is
unchanged: "awaiting your approval" is a label (merged PR, packet not done),
never a packet status. Nothing here writes to a workspace.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from grain.services import studio_workspace
from grain.services.studio_github import PullRequest, fetch_prs, match_pr
from grain.services.studio_workspace import PacketInfo, list_packets, load_workspace

STALE_AFTER = timedelta(days=7)


@dataclass(frozen=True)
class StudioItem:
    workspace: str
    task_id: str
    title: str
    status: str
    label: str
    pr_url: str | None
    pr_number: int | None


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


def classify(packet: PacketInfo, pr: PullRequest | None, now: datetime) -> tuple[str, str] | None:
    status = packet.status
    if status == "done":
        return None
    if pr is not None:
        if pr.state == "MERGED":
            return ("waiting_on_you", "awaiting your approval")
        if pr.state == "CLOSED":
            return ("waiting_on_you", "PR closed, needs a decision")
        return ("in_flight", "in review")
    if status in ("in_progress", "review", "needs_fix"):
        return ("in_flight", status.replace("_", " "))
    if status == "ready":
        return ("next", "ready")
    return None


def _is_stale(pr: PullRequest | None, now: datetime) -> bool:
    if pr is None or pr.state != "OPEN":
        return False
    return now - pr.created_at > STALE_AFTER or now - pr.updated_at > STALE_AFTER


def build_view(paths: list[Path], now: datetime, fetch=None, git_toplevel=None) -> StudioView:
    # None means "the module-level default, resolved at call time" so callers and tests can patch it.
    fetch = fetch or fetch_prs
    git_toplevel = git_toplevel or studio_workspace._git_toplevel
    sections: dict[str, list[StudioItem]] = {"in_flight": [], "waiting_on_you": [], "next": [], "stale": []}
    missing: list[str] = []
    unparsed: list[str] = []
    ambiguous: list[str] = []
    pr_cache: dict[str, list[PullRequest] | None] = {}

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
        is_dup = repo is not None and (repo, ws.scope) in duplicated
        display = str(ws.path.relative_to(ws.repo_root)) if is_dup else ws.name
        for packet in list_packets(ws):
            if packet.status == "unknown":
                unparsed.append(f"{display} {packet.task_id}")
                continue
            pr = None
            if prs and not is_dup:
                pr = match_pr(prs, packet.task_id, ws.scope, siblings.get(repo, frozenset()))
            placed = classify(packet, pr, now)
            if placed is None:
                continue
            section, label = placed
            item = StudioItem(
                workspace=display, task_id=packet.task_id, title=packet.title,
                status=packet.status, label=label,
                pr_url=pr.url if pr else None, pr_number=pr.number if pr else None,
            )
            sections[section].append(item)
            if section == "in_flight" and _is_stale(pr, now):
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
