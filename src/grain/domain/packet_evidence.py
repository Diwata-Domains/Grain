# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Packet reducer: apply branch and PR evidence to a packet's recorded status.

Same shape as Phase 37's kernel ``advance(state, event) -> state``: pure, no I/O.
Every status change walks the single packet transition table
(:data:`grain.domain.packets.ALLOWED_TRANSITIONS`); nothing here invents an edge.

Rules (work-model design §1):

- evidence only moves a packet forward (``ready < in_progress < review < done``);
- ``draft``, ``blocked`` and ``needs_fix`` are set by people or verdicts and are
  never changed by evidence (the facts are still recorded as flags);
- a merged PR leaves the packet in ``review`` until the founder approves it (``done``);
- a PR closed unmerged changes nothing and is flagged.

The derived state is computed on read; it is never written to ``task.md``.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from typing import Union

from grain.domain.packets import ALLOWED_TRANSITIONS


@dataclass(frozen=True)
class BranchSeen:
    """A branch linked to the packet exists (local or remote)."""


@dataclass(frozen=True)
class PrOpened:
    """A PR linked to the packet exists (open, or opened and since merged)."""


@dataclass(frozen=True)
class PrMerged:
    """The packet's PR merged."""


@dataclass(frozen=True)
class PrClosed:
    """The packet's PR was closed without merging."""


EvidenceEvent = Union[BranchSeen, PrOpened, PrMerged, PrClosed]


@dataclass(frozen=True)
class PacketState:
    status: str
    merged: bool = False
    pr_closed: bool = False


FROZEN: frozenset[str] = frozenset({"draft", "blocked", "needs_fix"})
_RANK: dict[str, int] = {"ready": 0, "in_progress": 1, "review": 2, "done": 3}
_TARGET: dict[type, str] = {BranchSeen: "in_progress", PrOpened: "review", PrMerged: "review"}


def _step(current: str, nxt: str) -> str:
    if nxt not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise ValueError(f"packet transition {current} -> {nxt} is not allowed")
    return nxt


def _path(start: str, target: str) -> list[str]:
    """Shortest walk through the transition table, moving forward in rank only."""
    queue: deque[list[str]] = deque([[start]])
    seen = {start}
    while queue:
        path = queue.popleft()
        if path[-1] == target:
            return path[1:]
        for nxt in sorted(ALLOWED_TRANSITIONS.get(path[-1], frozenset())):
            if nxt in seen or _RANK.get(nxt, -1) <= _RANK[path[-1]]:
                continue
            seen.add(nxt)
            queue.append(path + [nxt])
    return []


def advance_packet(state: PacketState, event: EvidenceEvent) -> PacketState:
    if isinstance(event, PrMerged):
        state = replace(state, merged=True, pr_closed=False)
    elif isinstance(event, PrClosed):
        return replace(state, pr_closed=True)
    target = _TARGET.get(type(event))
    if target is None or state.status in FROZEN or state.status not in _RANK:
        return state
    if _RANK[target] <= _RANK[state.status]:
        return state
    status = state.status
    for nxt in _path(status, target):
        status = _step(status, nxt)
    return replace(state, status=status)


def events_for(branch_seen: bool, pr_state: str | None) -> list[EvidenceEvent]:
    events: list[EvidenceEvent] = [BranchSeen()] if branch_seen else []
    if pr_state == "OPEN":
        events.append(PrOpened())
    elif pr_state == "MERGED":
        events += [PrOpened(), PrMerged()]
    elif pr_state == "CLOSED":
        events.append(PrClosed())
    return events


def derive(recorded: str, events: list[EvidenceEvent]) -> PacketState:
    state = PacketState(recorded)
    for event in events:
        state = advance_packet(state, event)
    return state


def label(state: PacketState, recorded: str, has_pr: bool) -> str:
    """How a derived state reads in views. Labels are never statuses."""
    if state.status == "done":
        return "done"
    if state.pr_closed:
        return "PR closed, needs a decision"
    if state.status in FROZEN and state.merged:
        return f"PR merged, packet still {state.status.replace('_', ' ')}"
    if state.status in FROZEN and has_pr:
        return f"in review, packet still {state.status.replace('_', ' ')}"
    if state.status == "review" and state.merged:
        return "awaiting your approval"
    if state.status == "review" and has_pr:
        return "in review"
    return state.status.replace("_", " ")
