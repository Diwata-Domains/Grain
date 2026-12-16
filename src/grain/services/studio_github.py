# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio PR index: one ``gh`` call per repo, matched to packets by branch.

A branch belongs to a packet when it carries the packet's task id and, inside a
multi-workspace repo, starts with the workspace scope
(``feature/<scope>-<slug>-TASK-####``). GitHub is optional: any failure returns
``None`` and the studio view falls back to recorded packet status.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

_FIELDS = "number,state,headRefName,url,updatedAt,createdAt,title"


@dataclass(frozen=True)
class PullRequest:
    number: int
    state: str
    branch: str
    url: str
    updated_at: datetime
    created_at: datetime
    title: str = ""


def _run(args: list[str], cwd: Path) -> tuple[int, str]:
    out = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False, timeout=60)
    return out.returncode, out.stdout


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fetch_prs(repo_root: Path, run: Callable[[list[str], Path], tuple[int, str]] = _run) -> list[PullRequest] | None:
    try:
        code, out = run(["gh", "pr", "list", "--state", "all", "--limit", "1000", "--json", _FIELDS], repo_root)
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None
    if code != 0:
        return None
    try:
        rows = json.loads(out)
        return [
            PullRequest(
                number=int(r["number"]),
                state=str(r["state"]),
                branch=str(r["headRefName"]),
                url=str(r["url"]),
                updated_at=_ts(r["updatedAt"]),
                created_at=_ts(r["createdAt"]),
                title=str(r.get("title") or ""),
            )
            for r in rows
        ]
    except (ValueError, KeyError, TypeError):
        return None


def _matches(branch: str, task_id: str, scope: str | None) -> bool:
    b = branch.lower()
    if not re.search(re.escape(task_id.lower()) + r"(?!\d)", b):
        return False
    if scope is None:
        return True
    tail = b.split("/", 1)[1] if "/" in b else b
    return tail.startswith(scope.lower() + "-")


def _title_matches(title: str, task_id: str, scope: str | None) -> bool:
    # Trace titles: "type(scope): summary [TASK-####]". Branches may omit the task id; titles don't.
    t = title.lower()
    if not re.search(re.escape(task_id.lower()) + r"(?!\d)", t):
        return False
    if scope is None:
        return True
    return re.match(r"^\w+\(" + re.escape(scope.lower()) + r"\)", t) is not None


def _has_task(pr: PullRequest, task_id: str) -> bool:
    pattern = re.escape(task_id.lower()) + r"(?!\d)"
    return bool(re.search(pattern, pr.branch.lower()) or re.search(pattern, pr.title.lower()))


def pr_owner(pr: PullRequest, siblings: frozenset[str]) -> str | None:
    """The sibling scope a PR belongs to, else None.

    A Trace title ``type(scope): …`` is lint-checked on every commit, so when present it
    decides: its scope if that is a sibling, otherwise the unscoped workspace. Only a
    title without a scope falls back to the branch, where the longest sibling prefix wins.
    """
    titled = re.match(r"^\w+\(([^)]+)\)", pr.title.strip().lower())
    if titled:
        named = titled.group(1)
        return next((s for s in siblings if s.lower() == named), None)
    b = pr.branch.lower()
    tail = b.split("/", 1)[1] if "/" in b else b
    for scope in sorted(siblings, key=len, reverse=True):
        if tail.startswith(scope.lower() + "-"):
            return scope
    return None


def match_pr(
    prs: list[PullRequest], task_id: str, scope: str | None, siblings: frozenset[str] | None = None
) -> PullRequest | None:
    """Find a packet's PR. With ``siblings`` (every scope in the same repo, this one included),
    a PR belongs to exactly one workspace: the longest scope it names, or the unscoped one if none."""
    if siblings is None:
        hits = [p for p in prs if _matches(p.branch, task_id, scope) or _title_matches(p.title, task_id, scope)]
    else:
        hits = [p for p in prs if _has_task(p, task_id) and pr_owner(p, siblings) == scope]
    if not hits:
        return None
    return max(hits, key=lambda p: (p.state == "OPEN", p.updated_at))
