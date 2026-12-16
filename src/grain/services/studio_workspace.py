# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio workspace reading: a workspace's identity and its task packets.

Read-only. ``scope`` is what links a packet to its PR branch
(``feature/<scope>-<slug>-TASK-####``). A workspace at its git repo's root
has no scope: its task ids are unique in that repo, so the id alone matches.
"""

from __future__ import annotations

import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from grain.domain.packets import TASK_ID_PATTERN, parse_task_metadata


@dataclass(frozen=True)
class Workspace:
    path: Path
    name: str
    scope: str | None
    repo_root: Path | None


@dataclass(frozen=True)
class PacketInfo:
    workspace: str
    task_id: str
    title: str
    status: str
    packet_dir: Path


def _git_toplevel(path: Path) -> Path | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=False,
        )
    except FileNotFoundError:
        return None
    return Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None


def _read_toml(path: Path) -> dict:
    try:
        return tomllib.loads((path / "grain.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def load_workspace(path: Path, git_toplevel: Callable[[Path], Path | None] = _git_toplevel) -> Workspace:
    data = _read_toml(path)
    project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
    name = str(project.get("name") or path.name)
    repo_root = git_toplevel(path)
    is_repo_root = repo_root is not None and repo_root.resolve() == path.resolve()
    scope = None if is_repo_root else str(project.get("scope") or name)
    return Workspace(path=path, name=name, scope=scope, repo_root=repo_root)


def _title(task_md: Path, fallback: str) -> str:
    try:
        for line in task_md.read_text(encoding="utf-8").splitlines():
            if line.startswith("# Task:"):
                return line[len("# Task:"):].strip() or fallback
    except (OSError, ValueError):
        pass
    return fallback


def list_packets(ws: Workspace) -> list[PacketInfo]:
    paths = _read_toml(ws.path).get("paths", {})
    tasks_root = ws.path / str(paths.get("tasks", "tasks") if isinstance(paths, dict) else "tasks")
    if not tasks_root.is_dir():
        return []
    packets: list[PacketInfo] = []
    for d in sorted(tasks_root.iterdir()):
        match = TASK_ID_PATTERN.search(d.name)
        if not d.is_dir() or d.name == "archive" or match is None:
            continue
        task_md = d / "task.md"
        try:
            status = parse_task_metadata(task_md).get("status", "").split()[:1]
        except (OSError, ValueError):  # ValueError covers a non-UTF-8 task.md
            status = []
        packets.append(PacketInfo(
            workspace=ws.name,
            task_id=match.group(0),
            title=_title(task_md, d.name),
            status=status[0] if status else "unknown",
            packet_dir=d,
        ))
    return packets
