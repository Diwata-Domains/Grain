# SPDX-FileCopyrightText: 2024-2026 Shaznay Sison
# SPDX-License-Identifier: MIT

"""grain studio — one read-only view across every registered workspace."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import click

from grain.services.studio_registry import load_registry, registry_path, save_registry, scan_workspaces
from grain.services.studio_service import StudioView, build_view, view_to_dict

_SECTIONS = (("In flight", "in_flight"), ("Waiting on you", "waiting_on_you"), ("Next", "next"), ("Stale", "stale"))


@click.group("studio", invoke_without_command=True)
@click.pass_context
def studio_group(ctx):
    """Show what's in flight, waiting on you, next and stale across workspaces.

    \b
    Examples:
      grain studio scan ~/Diwata
      grain studio
      grain --format json studio
    """
    if ctx.invoked_subcommand is None:
        ctx.invoke(show_cmd)


@studio_group.command("show")
@click.pass_context
def show_cmd(ctx):
    """Print the studio view (the default)."""
    fmt = (ctx.find_root().obj or {}).get("fmt", "text")
    paths = load_registry(registry_path())
    if not paths and fmt != "json":
        click.echo("No workspaces registered. Run: grain studio scan <dir>")
        return
    view = build_view(paths, datetime.now(tz=timezone.utc))
    if fmt == "json":
        click.echo(json.dumps(view_to_dict(view), indent=2))
        return
    _print_text(view)


def _print_text(view: StudioView) -> None:
    for heading, key in _SECTIONS:
        items = getattr(view, key)
        click.echo(f"{heading} ({len(items)})")
        for i in items:
            recorded = f"  (task.md: {i.recorded})" if i.recorded and i.recorded != i.status else ""
            click.echo(f"  {i.workspace}  {i.task_id}  {i.label}{recorded}  {i.title}  {i.pr_url or '-'}")
        click.echo("")
    for repo, ok in sorted(view.github.items()):
        if not ok:
            click.echo(f"github: unavailable for {repo}")
    for path in view.missing:
        click.echo(f"missing: {path}")
    for entry in view.unparsed:
        click.echo(f"unparsed task.md: {entry}")
    for entry in view.ambiguous:
        click.echo(f"same scope in one repo, PRs not linked (set a distinct `scope` in grain.toml): {entry}")


@studio_group.command("scan")
@click.argument("root", type=click.Path(exists=True, file_okay=False, path_type=Path))
def scan_cmd(root: Path):
    """Add every workspace under ROOT to the registry."""
    path = registry_path()
    found = scan_workspaces(root.resolve())
    save_registry(path, load_registry(path) + found)
    click.echo(f"Found {len(found)} workspace(s). Registry: {path}")


@studio_group.command("add")
@click.argument("workspace", type=click.Path(exists=True, file_okay=False, path_type=Path))
def add_cmd(workspace: Path):
    """Add one workspace to the registry."""
    path = registry_path()
    save_registry(path, load_registry(path) + [workspace.resolve()])
    click.echo(f"Added {workspace.resolve()}")


@studio_group.command("remove")
@click.argument("workspace", type=click.Path(path_type=Path))
def remove_cmd(workspace: Path):
    """Remove one workspace from the registry."""
    path = registry_path()
    target = {str(workspace), str(workspace.resolve())}
    save_registry(path, [p for p in load_registry(path) if str(p) not in target])
    click.echo(f"Removed {workspace}")
