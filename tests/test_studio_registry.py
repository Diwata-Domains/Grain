# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""The studio registry lists every Grain workspace the founder tracks."""

from grain.services.studio_registry import load_registry, registry_path, save_registry, scan_workspaces


def test_load_missing_returns_empty(tmp_path):
    assert load_registry(tmp_path / "studio.toml") == []


def test_save_then_load_roundtrip_sorted_deduped(tmp_path):
    p = tmp_path / "cfg" / "studio.toml"
    save_registry(p, [tmp_path / "b", tmp_path / "a", tmp_path / "a"])
    assert load_registry(p) == [tmp_path / "a", tmp_path / "b"]


def test_scan_finds_grain_toml_and_skips_excluded(tmp_path):
    for d in ["apps/apex", "products/grain/examples/demo", "node_modules/x", "Infra"]:
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "grain.toml").write_text("[project]\nname='x'\n")
    assert scan_workspaces(tmp_path) == sorted([tmp_path / "apps/apex", tmp_path / "Infra"])


def test_scan_respects_max_depth(tmp_path):
    deep = tmp_path / "a/b/c/d/e"
    deep.mkdir(parents=True)
    (deep / "grain.toml").write_text("")
    assert scan_workspaces(tmp_path, max_depth=4) == []


def test_registry_path_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAIN_STUDIO_CONFIG", str(tmp_path / "s.toml"))
    assert registry_path() == tmp_path / "s.toml"


def test_path_with_quote_roundtrips(tmp_path):
    p = tmp_path / "s.toml"
    odd = tmp_path / 'we"ird'
    save_registry(p, [odd])
    assert load_registry(p) == [odd]


def test_scan_finds_workspaces_marked_only_by_project_rules(tmp_path):
    old = tmp_path / "products/assay/docs/runtime"
    old.mkdir(parents=True)
    (old / "PROJECT_RULES.md").write_text("# rules\n")
    assert scan_workspaces(tmp_path) == [tmp_path / "products/assay"]
