# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Derived packet status: recorded status + branch/PR evidence, through the packet reducer.

Computed on read, never written to ``task.md``. The PR lookup is slice 1's
(``studio_github.match_pr``), keyed by scope + task id. Without GitHub (no ``gh``,
no ``GRAIN_GITHUB_TOKEN``) the derived status is the recorded one.

Workspace-local reads (``grain task views``, reconcile) derive only when the
workspace opts in::

    # grain.toml
    [status]
    derived = true
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from grain.domain.packet_evidence import derive, events_for, label
from grain.services import studio_github, studio_workspace
from grain.services.studio_github import PullRequest, match_branch, match_pr
from grain.services.studio_workspace import PacketInfo, Workspace, list_packets, load_workspace


@dataclass(frozen=True)
class Evidence:
    prs: list[PullRequest] | None  # None: GitHub unavailable, fall back to recorded status
    branches: list[str]


@dataclass(frozen=True)
class Derived:
    task_id: str
    status: str
    recorded: str
    label: str
    pr: PullRequest | None
    branch: str | None
    packet_dir: Path | None = None


def derive_packet(
    task_id: str,
    recorded: str,
    scope: str | None,
    siblings: frozenset[str] | None,
    evidence: Evidence | None,
    packet_dir: Path | None = None,
) -> Derived:
    if evidence is None or evidence.prs is None:
        return Derived(task_id, recorded, recorded, label(derive(recorded, []), recorded, False), None, None, packet_dir)
    pr = match_pr(evidence.prs, task_id, scope, siblings)
    branch = match_branch(evidence.branches, task_id, scope, siblings)
    state = derive(recorded, events_for(branch is not None, pr.state if pr else None))
    return Derived(task_id, state.status, recorded, label(state, recorded, pr is not None), pr, branch, packet_dir)


def is_opted_in(root: Path) -> bool:
    try:
        data = tomllib.loads((root / "grain.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    section = data.get("status")
    return isinstance(section, dict) and section.get("derived") is True


def repo_siblings(repo_root: Path) -> frozenset[str]:
    """Every workspace scope in a repo, so a PR belongs to exactly one workspace."""
    from grain.services.studio_registry import scan_workspaces

    scopes = {load_workspace(p, git_toplevel=lambda _p: repo_root).scope for p in scan_workspaces(repo_root)}
    return frozenset(s for s in scopes if s is not None)


def gather_evidence(
    repo_root: Path,
    prs: Callable[[Path], list[PullRequest] | None] | None = None,
    branches: Callable[[Path], list[str]] | None = None,
) -> Evidence:
    fetch = prs or studio_github.cached_prs
    list_b = branches or studio_github.list_branches
    return Evidence(prs=fetch(repo_root), branches=list_b(repo_root))


def derive_workspace(
    root: Path,
    evidence: Evidence | None = None,
    siblings: frozenset[str] | None = None,
    git_toplevel: Callable[[Path], Path | None] | None = None,
) -> list[Derived]:
    """Derived status for every packet in one workspace (evidence gathered if not given)."""
    ws: Workspace = load_workspace(root, git_toplevel=git_toplevel or studio_workspace._git_toplevel)
    if ws.repo_root is not None:
        if evidence is None:
            evidence = gather_evidence(ws.repo_root)
        if siblings is None:
            siblings = repo_siblings(ws.repo_root)
    packets: list[PacketInfo] = list_packets(ws)
    return [
        derive_packet(p.task_id, p.status, ws.scope, siblings, evidence, p.packet_dir)
        for p in packets
        if p.status != "unknown"
    ]
