"""Minimal local project initialization for the installed gqd command."""

from __future__ import annotations

import argparse
from pathlib import Path

from gqd import __version__
from gqd.core.config import GQDConfig
from gqd.core.constants import ProjectLayout
from gqd.core.state import ProjectState, StateEngine


def main() -> None:
    parser = argparse.ArgumentParser(prog="gqd")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Initialize a local project's state")
    init.add_argument("directory", nargs="?", type=Path, default=Path("."))
    init.add_argument("--name", help="Project name (defaults to directory name)")
    args = parser.parse_args()

    layout = ProjectLayout(root=args.directory.resolve())
    if layout.gqd_dir.exists():
        parser.error(f"{layout.gqd_dir} already exists; existing state was not changed")
    try:
        layout.ensure_dirs()
        GQDConfig().save(layout)
        StateEngine(layout).save(ProjectState(project_name=args.name or layout.root.name))
    except OSError as exc:
        parser.exit(1, f"Unable to initialize project: {exc}\n")
    print(f"Initialized local project: {layout.root}")


if __name__ == "__main__":
    main()
