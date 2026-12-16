# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""Studio indexes PRs per repo and links them to packets by scope + task id."""

from datetime import datetime, timezone

from grain.services.studio_github import PullRequest, fetch_prs, match_pr

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 10, tzinfo=timezone.utc)
T2 = datetime(2026, 12, 15, tzinfo=timezone.utc)
APEX = PullRequest(326, "MERGED", "feature/apex-desktop-shell-TASK-0004", "u", T1, T0)
ASSAY = PullRequest(410, "OPEN", "feature/assay-agent-tickets-TASK-0004", "u", T2, T0)


def test_scope_disambiguates_same_task_id():
    assert match_pr([APEX, ASSAY], "TASK-0004", "apex").number == 326
    assert match_pr([APEX, ASSAY], "TASK-0004", "assay").number == 410


def test_no_scope_matches_task_id_alone_prefers_open():
    assert match_pr([APEX, ASSAY], "TASK-0004", None).number == 410


def test_scope_match_is_case_insensitive():
    pr = PullRequest(1, "OPEN", "Feature/Apex-thing-task-0009", "u", T1, T0)
    assert match_pr([pr], "TASK-0009", "apex") is pr


def test_scope_prefix_does_not_match_longer_scope():
    pr = PullRequest(2, "OPEN", "feature/apex-desktop-TASK-0004", "u", T1, T0)
    assert match_pr([pr], "TASK-0004", "ape") is None


def test_task_id_must_not_be_a_prefix_of_a_longer_number():
    pr = PullRequest(3, "OPEN", "feature/apex-x-TASK-00041", "u", T1, T0)
    assert match_pr([pr], "TASK-0004", "apex") is None


def test_fetch_returns_none_when_gh_fails(tmp_path):
    assert fetch_prs(tmp_path, run=lambda a, c: (1, "")) is None


def test_fetch_returns_none_when_gh_missing(tmp_path):
    def boom(a, c):
        raise FileNotFoundError
    assert fetch_prs(tmp_path, run=boom) is None


def test_fetch_returns_none_on_bad_json(tmp_path):
    assert fetch_prs(tmp_path, run=lambda a, c: (0, "not json")) is None


def test_fetch_parses_json(tmp_path):
    out = ('[{"number":5,"state":"OPEN","headRefName":"b","url":"u",'
           '"updatedAt":"2026-12-16T10:00:00Z","createdAt":"2026-12-10T10:00:00Z"}]')
    pr = fetch_prs(tmp_path, run=lambda a, c: (0, out))[0]
    assert (pr.number, pr.updated_at) == (5, datetime(2026, 12, 16, 10, tzinfo=timezone.utc))


def test_title_matches_when_branch_has_no_task_id():
    pr = PullRequest(327, "MERGED", "chore/apex-workflow-reentry", "u", T1, T0,
                     title="docs(apex): restore workflow truth and seed grain files [TASK-0005]")
    assert match_pr([pr], "TASK-0005", "apex") is pr
    assert match_pr([pr], "TASK-0005", "assay") is None


def test_title_without_scope_parens_matches_only_unscoped():
    pr = PullRequest(8, "OPEN", "fix/thing", "u", T1, T0, title="Phase 19 work [TASK-0058]")
    assert match_pr([pr], "TASK-0058", None) is pr
    assert match_pr([pr], "TASK-0058", "diwa") is None


SIBLINGS = frozenset({"apex", "sanctum", "scry", "scry-crucible"})


def test_unscoped_root_rejects_prs_claimed_by_a_sibling_scope():
    sanctum = PullRequest(240, "MERGED", "feature/sanctum-neighbourhood-TASK-0019", "u", T1, T0)
    titled = PullRequest(268, "MERGED", "chore/misc", "u", T1, T0, title="feat(apex): thing [TASK-0019]")
    own = PullRequest(300, "OPEN", "chore/root-cleanup-TASK-0019", "u", T1, T0, title="chore: root [TASK-0019]")
    assert match_pr([sanctum, titled], "TASK-0019", None, SIBLINGS) is None
    assert match_pr([sanctum, titled, own], "TASK-0019", None, SIBLINGS) is own


def test_longest_sibling_scope_wins():
    pr = PullRequest(7, "OPEN", "feature/scry-crucible-foo-TASK-0007", "u", T1, T0)
    assert match_pr([pr], "TASK-0007", "scry", SIBLINGS) is None
    assert match_pr([pr], "TASK-0007", "scry-crucible", SIBLINGS) is pr


def test_fetch_asks_for_1000_prs(tmp_path):
    seen = []
    fetch_prs(tmp_path, run=lambda a, c: seen.append(a) or (0, "[]"))
    assert seen[0][seen[0].index("--limit") + 1] == "1000"


def test_scoped_title_beats_branch_prefix():
    # Branch says assay, the lint-checked title says studio (not a workspace): the root owns it.
    pr = PullRequest(328, "MERGED", "feature/assay-agent-ticketing", "u", T1, T0,
                     title="docs(studio): add designs [TASK-0093]")
    assert match_pr([pr], "TASK-0093", None, frozenset({"assay", "apex"})) is pr
    assert match_pr([pr], "TASK-0093", "assay", frozenset({"assay", "apex"})) is None


def test_branch_decides_when_title_has_no_scope():
    pr = PullRequest(32, "MERGED", "feature/diwa-domains-surface", "u", T1, T0,
                     title="Domain detail — the manifest made legible [TASK-0023]")
    assert match_pr([pr], "TASK-0023", "diwa", frozenset({"diwa", "apex"})) is pr
