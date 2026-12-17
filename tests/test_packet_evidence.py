# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

import pytest

from grain.domain.packet_evidence import (
    BranchSeen,
    PacketState,
    PrClosed,
    PrMerged,
    PrOpened,
    advance_packet,
    derive,
    events_for,
    label,
)
from grain.domain.packets import ALLOWED_TRANSITIONS


def test_events_for_orders_branch_before_pr():
    assert events_for(True, None) == [BranchSeen()]
    assert events_for(False, "OPEN") == [PrOpened()]
    assert events_for(True, "MERGED") == [BranchSeen(), PrOpened(), PrMerged()]
    assert events_for(False, "CLOSED") == [PrClosed()]
    assert events_for(False, None) == []


@pytest.mark.parametrize(
    "recorded,branch,pr,expected",
    [
        ("ready", False, None, "ready"),
        ("ready", True, None, "in_progress"),
        ("ready", False, "OPEN", "review"),
        ("in_progress", True, "OPEN", "review"),
        ("in_progress", False, "MERGED", "review"),
        ("ready", False, "MERGED", "review"),
        ("review", False, "MERGED", "review"),
        ("done", True, "MERGED", "done"),
        ("done", False, "OPEN", "done"),
        ("in_progress", True, "CLOSED", "in_progress"),
        ("review", False, "CLOSED", "review"),
    ],
)
def test_derived_status_table(recorded, branch, pr, expected):
    assert derive(recorded, events_for(branch, pr)).status == expected


@pytest.mark.parametrize("frozen", ["draft", "blocked", "needs_fix"])
@pytest.mark.parametrize("pr", [None, "OPEN", "MERGED", "CLOSED"])
def test_frozen_statuses_never_change(frozen, pr):
    assert derive(frozen, events_for(True, pr)).status == frozen


def test_evidence_never_moves_backwards():
    assert advance_packet(PacketState("review"), BranchSeen()).status == "review"
    assert advance_packet(PacketState("review"), PrOpened()).status == "review"


def test_merged_and_closed_flags():
    assert derive("in_progress", events_for(False, "MERGED")).merged is True
    s = derive("in_progress", events_for(False, "CLOSED"))
    assert s.pr_closed is True and s.merged is False


def test_unknown_status_is_left_alone():
    assert derive("superseded", events_for(True, "MERGED")).status == "superseded"


def test_every_step_is_an_allowed_transition(monkeypatch):
    seen: list[tuple[str, str]] = []
    import grain.domain.packet_evidence as pe

    real = pe._step
    def spy(cur, nxt):
        seen.append((cur, nxt))
        return real(cur, nxt)
    monkeypatch.setattr(pe, "_step", spy)
    derive("ready", events_for(True, "MERGED"))
    assert seen == [("ready", "in_progress"), ("in_progress", "review")]
    assert all(n in ALLOWED_TRANSITIONS[c] for c, n in seen)


@pytest.mark.parametrize(
    "state,recorded,has_pr,expected",
    [
        (PacketState("review", merged=True), "in_progress", True, "awaiting your approval"),
        (PacketState("review"), "in_progress", True, "in review"),
        (PacketState("review"), "review", False, "review"),
        (PacketState("in_progress"), "ready", False, "in progress"),
        (PacketState("ready"), "ready", False, "ready"),
        (PacketState("done"), "done", True, "done"),
        (PacketState("in_progress", pr_closed=True), "in_progress", True, "PR closed, needs a decision"),
        (PacketState("draft", merged=True), "draft", True, "PR merged, packet still draft"),
        (PacketState("needs_fix"), "needs_fix", False, "needs fix"),
        (PacketState("needs_fix"), "needs_fix", True, "in review, packet still needs fix"),
    ],
)
def test_labels(state, recorded, has_pr, expected):
    assert label(state, recorded, has_pr) == expected
