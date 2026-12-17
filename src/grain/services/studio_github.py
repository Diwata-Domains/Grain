# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio PR index: one ``gh`` call per repo, matched to packets by branch.

A branch belongs to a packet when it carries the packet's task id and, inside a
multi-workspace repo, starts with the workspace scope
(``feature/<scope>-<slug>-TASK-####``). GitHub is optional: any failure returns
``None`` and the studio view falls back to recorded packet status.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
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
    except (ValueError, KeyError, TypeError, AttributeError):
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
    return branch_owner(pr.branch, siblings)


def branch_owner(branch: str, siblings: frozenset[str]) -> str | None:
    """The sibling scope a branch names (longest prefix wins), else None (the unscoped workspace)."""
    b = branch.lower()
    tail = b.split("/", 1)[1] if "/" in b else b
    for scope in sorted(siblings, key=len, reverse=True):
        if tail.startswith(scope.lower() + "-"):
            return scope
    return None


def match_branch(
    branches: list[str], task_id: str, scope: str | None, siblings: frozenset[str] | None = None
) -> str | None:
    """A packet's branch: it carries the task id and belongs to this scope (same rules as PRs)."""
    pattern = re.escape(task_id.lower()) + r"(?!\d)"
    for branch in sorted(branches):
        if siblings is None:
            if _matches(branch, task_id, scope):
                return branch
        elif re.search(pattern, branch.lower()) and branch_owner(branch, siblings) == scope:
            return branch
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


# ── GitHub without gh: GRAIN_GITHUB_TOKEN ────────────────────────────────────

_TOKEN_ENV = "GRAIN_GITHUB_TOKEN"
_API = "https://api.github.com"
_REMOTE = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$")


def _origin_url(repo_root: Path) -> str | None:
    try:
        code, out = _run(["git", "remote", "get-url", "origin"], repo_root)
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None
    return out.strip() if code == 0 and out.strip() else None


def _http_get(url: str, headers: dict[str, str]) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed https host)
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, ""


def fetch_prs_token(
    repo_root: Path,
    token: str,
    http_get: Callable[[str, dict[str, str]], tuple[int, str]] = _http_get,
    remote: Callable[[Path], str | None] = _origin_url,
    max_pages: int = 10,
) -> list[PullRequest] | None:
    """The same PR list as :func:`fetch_prs`, read from the REST API with a token."""
    url = remote(repo_root)
    m = _REMOTE.search(url or "")
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    prs: list[PullRequest] = []
    try:
        for page in range(1, max_pages + 1):
            code, body = http_get(f"{_API}/repos/{owner}/{repo}/pulls?state=all&per_page=100&page={page}", headers)
            if code != 200:
                return None
            rows = json.loads(body)
            for r in rows:
                state = "MERGED" if r.get("merged_at") else ("OPEN" if r["state"] == "open" else "CLOSED")
                prs.append(PullRequest(
                    number=int(r["number"]), state=state, branch=str(r["head"]["ref"]),
                    url=str(r["html_url"]), updated_at=_ts(r["updated_at"]),
                    created_at=_ts(r["created_at"]), title=str(r.get("title") or ""),
                ))
            if len(rows) < 100:
                break
    except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
        return None
    return prs


def fetch_prs_any(repo_root: Path) -> list[PullRequest] | None:
    """``gh`` first, then ``GRAIN_GITHUB_TOKEN``; None when neither works."""
    prs = fetch_prs(repo_root)
    if prs is None and os.environ.get(_TOKEN_ENV):
        prs = fetch_prs_token(repo_root, os.environ[_TOKEN_ENV])
    return prs


# ── Short cache, so repeated reads don't refetch ─────────────────────────────

PR_CACHE_TTL = 120  # seconds; override with GRAIN_PR_CACHE_TTL


def _cache_dir() -> Path:
    override = os.environ.get("GRAIN_CACHE_DIR")
    if override:
        return Path(override) / "prs"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "grain" / "prs"


def _cache_ttl() -> int:
    try:
        return int(os.environ.get("GRAIN_PR_CACHE_TTL", PR_CACHE_TTL))
    except ValueError:
        return PR_CACHE_TTL


def cached_prs(
    repo_root: Path,
    now: datetime | None = None,
    ttl: int | None = None,
    fetch: Callable[[Path], list[PullRequest] | None] | None = None,
) -> list[PullRequest] | None:
    """PRs for a repo, reused for ``ttl`` seconds. Failures are never cached."""
    now = now or datetime.now(tz=timezone.utc)
    ttl = _cache_ttl() if ttl is None else ttl
    fetch = fetch or fetch_prs_any
    key = hashlib.sha1(str(Path(repo_root).resolve()).encode()).hexdigest()[:16]
    path = _cache_dir() / f"{key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        age = (now - _ts(data["fetched_at"])).total_seconds()
        if 0 <= age < ttl:
            return [
                PullRequest(**{**r, "updated_at": _ts(r["updated_at"]), "created_at": _ts(r["created_at"])})
                for r in data["prs"]
            ]
    except Exception:  # noqa: BLE001 — any unreadable cache is a miss, never an error
        pass
    prs = fetch(repo_root)
    if prs is not None:
        rows = [{**asdict(p), "updated_at": p.updated_at.isoformat(), "created_at": p.created_at.isoformat()} for p in prs]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"fetched_at": now.isoformat(), "prs": rows}), encoding="utf-8")
            os.chmod(tmp, 0o600)  # PR titles of private repos
            os.replace(tmp, path)
        except OSError:
            pass
    return prs


# ── Branches (local git; no GitHub needed) ───────────────────────────────────

def list_branches(repo_root: Path, run: Callable[[list[str], Path], tuple[int, str]] = _run) -> list[str]:
    """Local and remote branch names, remote prefix stripped, deduplicated."""
    try:
        code, out = run(["git", "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes"], repo_root)
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return []
    if code != 0:
        return []
    names: set[str] = set()
    for ref in out.splitlines():
        ref = ref.strip()
        if ref.startswith("refs/heads/"):
            names.add(ref[len("refs/heads/"):])
        elif ref.startswith("refs/remotes/"):
            rest = ref[len("refs/remotes/"):]
            if "/" in rest and not rest.endswith("/HEAD"):
                names.add(rest.split("/", 1)[1])
    return sorted(names)


def branch_last_commit(
    repo_root: Path, run: Callable[[list[str], Path], tuple[int, str]] = _run
) -> dict[str, datetime]:
    """Newest commit time per branch name (local or remote, remote prefix stripped)."""
    try:
        code, out = run(
            ["git", "for-each-ref", "--format=%(refname) %(committerdate:iso-strict)", "refs/heads", "refs/remotes"],
            repo_root,
        )
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return {}
    if code != 0:
        return {}
    dates: dict[str, datetime] = {}
    for line in out.splitlines():
        ref, _, stamp = line.strip().partition(" ")
        if ref.startswith("refs/heads/"):
            name = ref[len("refs/heads/"):]
        elif ref.startswith("refs/remotes/") and "/" in ref[len("refs/remotes/"):] and not ref.endswith("/HEAD"):
            name = ref[len("refs/remotes/"):].split("/", 1)[1]
        else:
            continue
        try:
            when = datetime.fromisoformat(stamp)
        except ValueError:
            continue
        if name not in dates or when > dates[name]:
            dates[name] = when
    return dates
