# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio registry: the user-level list of Grain workspaces ``grain studio`` reads.

Stored as ``workspaces = ["/abs/path", ...]`` in ``~/.config/grain/studio.toml``
(override with ``GRAIN_STUDIO_CONFIG``). This is the only user file the studio view
ever writes, and only through ``grain studio scan|add|remove``; besides it, a short-lived
PR cache lives under ``~/.cache/grain/prs/``. Nothing is written in any workspace.
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path

_ENV = "GRAIN_STUDIO_CONFIG"
_EXCLUDED = frozenset({"node_modules", ".git", "dist", "target", "worktrees", "examples", ".venv"})


def registry_path() -> Path:
    override = os.environ.get(_ENV)
    if override:
        return Path(override)
    return Path.home() / ".config" / "grain" / "studio.toml"


def load_registry(path: Path) -> list[Path]:
    if not path.exists():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [Path(p) for p in data.get("workspaces", [])]


def save_registry(path: Path, workspaces: list[Path]) -> None:
    unique = sorted({str(Path(w)) for w in workspaces})
    # A JSON string literal is a valid TOML basic string, quotes and backslashes included.
    body = "workspaces = [\n" + "".join(f"  {json.dumps(p)},\n" for p in unique) + "]\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def scan_workspaces(root: Path, max_depth: int = 4) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        depth = len(current.relative_to(root).parts)
        dirnames[:] = [d for d in dirnames if d not in _EXCLUDED and depth < max_depth]
        # A workspace is marked by grain.toml, or, for older workspaces, by Grain's own
        # repo marker docs/runtime/PROJECT_RULES.md (see adapters/filesystem.py).
        if "grain.toml" in filenames or (current / "docs" / "runtime" / "PROJECT_RULES.md").is_file():
            found.append(current)
    return sorted(found)
